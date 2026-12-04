from datetime import date
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.models import BudgetBucket, BudgetMonth, FundMove
from app.schemas.finance import (
    BucketCreate,
    BucketRead,
    BucketUpdate,
    BudgetBasisSet,
    BudgetMonthStatus,
    FundMoveCreate,
    FundMoveRead,
    FundsOverview,
)
from app.services import reports
from app.services.fx import convert, get_rate_map, quantize_money

router = APIRouter(prefix="/budget", tags=["budget"])


def _get(db: DbSession, bucket_id: int) -> BudgetBucket:
    bucket = db.get(BudgetBucket, bucket_id)
    if bucket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bucket not found")
    return bucket


def _commit(db: DbSession) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A bucket with that name already exists"
        ) from exc


# ------------------------------------------------------------------ the rule
#
# Every change to the rule first pins finished months to the percentages they
# had, so a change applies from this month on and past balances don't move.


@router.get("/buckets", response_model=list[BucketRead])
def list_buckets(db: DbSession, current_user: CurrentUser) -> list[BudgetBucket]:
    return list(db.scalars(select(BudgetBucket).order_by(BudgetBucket.sort_order)).all())


def _today_convert(db: DbSession, amount: Decimal, src: str, dst: str) -> Decimal:
    """At today's rate; 422 when there isn't one."""
    if src == dst:
        return amount
    rates = get_rate_map(db)
    base_value = convert(amount, src, rates)
    rate = rates.get(dst) if dst != settings.base_currency else Decimal(1)
    if base_value is None or not rate:
        missing = src if base_value is None else dst
        raise HTTPException(
            status_code=422,
            detail=f"No exchange rate for {missing} yet — refresh rates in Settings",
        )
    return quantize_money(base_value / Decimal(rate))


def _check_supported(code: str) -> None:
    if code not in settings.currency_set:
        raise HTTPException(status_code=422, detail=f"{code} isn't a supported currency")


def _check_cover(db: DbSession, bucket_id: int | None, cover_from_id: int | None) -> None:
    """The cover bucket exists, isn't the bucket itself, and doesn't lead back to it."""
    if cover_from_id is None:
        return
    seen = {bucket_id}
    current: int | None = cover_from_id
    while current is not None:
        if current in seen:
            raise HTTPException(
                status_code=422, detail="Two buckets can't cover each other — pick another one"
            )
        seen.add(current)
        current = _get(db, current).cover_from_id


@router.post("/buckets", response_model=BucketRead, status_code=status.HTTP_201_CREATED)
def create_bucket(payload: BucketCreate, db: DbSession, current_user: CurrentUser) -> BudgetBucket:
    data = payload.model_dump()
    data["currency"] = data.get("currency") or settings.base_currency
    _check_supported(data["currency"])
    _check_cover(db, None, data.get("cover_from_id"))
    reports.freeze_past_shares(db)
    bucket = BudgetBucket(**data)
    db.add(bucket)
    _commit(db)
    db.refresh(bucket)
    return bucket


@router.patch("/buckets/{bucket_id}", response_model=BucketRead)
def update_bucket(
    bucket_id: int, payload: BucketUpdate, db: DbSession, current_user: CurrentUser
) -> BudgetBucket:
    """A new currency re-counts the bucket's history in that currency; its
    moves are converted at today's rate."""
    bucket = _get(db, bucket_id)
    data = payload.model_dump(exclude_unset=True)
    if "cover_from_id" in data:
        _check_cover(db, bucket_id, data["cover_from_id"])
    if "percent" in data and Decimal(data["percent"]) != Decimal(bucket.percent):
        reports.freeze_past_shares(db)
    new_currency = data.get("currency")
    if new_currency and new_currency != bucket.currency:
        _check_supported(new_currency)
        moves = db.scalars(
            select(FundMove).where(
                or_(FundMove.from_bucket_id == bucket_id, FundMove.to_bucket_id == bucket_id)
            )
        ).all()
        for move in moves:
            if move.from_bucket_id == bucket_id and move.from_amount is not None:
                move.from_amount = _today_convert(
                    db, Decimal(move.from_amount), bucket.currency, new_currency
                )
            if move.to_bucket_id == bucket_id and move.to_amount is not None:
                move.to_amount = _today_convert(
                    db, Decimal(move.to_amount), bucket.currency, new_currency
                )
    for field, value in data.items():
        if field == "currency" and value is None:
            continue
        setattr(bucket, field, value)
    _commit(db)
    db.refresh(bucket)
    return bucket


@router.delete("/buckets/{bucket_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bucket(
    bucket_id: int,
    db: DbSession,
    current_user: CurrentUser,
    move_to: int | None = Query(default=None, description="Bucket that takes over its balance"),
) -> Response:
    """Categories mapped to it become unassigned.

    With `move_to`, whatever it holds goes to that bucket first (or, if it's
    overspent, that bucket covers the gap). Without it, the balance is dropped.
    """
    bucket = _get(db, bucket_id)
    if move_to is not None:
        if move_to == bucket_id:
            raise HTTPException(status_code=422, detail="Pick a different bucket")
        other = _get(db, move_to)
        balance = quantize_money(reports.Ledger(db).balance(bucket_id))
        if balance != 0:
            mine = abs(balance)
            theirs = _today_convert(db, mine, bucket.currency, other.currency)
            db.add(
                FundMove(
                    moved_on=date.today(),
                    from_bucket_id=bucket_id if balance > 0 else move_to,
                    to_bucket_id=move_to if balance > 0 else bucket_id,
                    from_amount=mine if balance > 0 else theirs,
                    to_amount=theirs if balance > 0 else mine,
                    note=f"Balance of {bucket.name}, removed",
                )
            )
    reports.freeze_past_shares(db)
    db.delete(bucket)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- the months


@router.get("/month", response_model=BudgetMonthStatus)
def month_status(
    db: DbSession,
    current_user: CurrentUser,
    year: int | None = Query(default=None, ge=1970, le=2999),
    month: int | None = Query(default=None, ge=1, le=12),
) -> BudgetMonthStatus:
    today = date.today()
    return reports.budget_status(db, year or today.year, month or today.month)


@router.put("/month/{year}/{month}/basis", response_model=BudgetMonthStatus)
def set_basis(
    year: int, month: int, payload: BudgetBasisSet, db: DbSession, current_user: CurrentUser
) -> BudgetMonthStatus:
    if not 1 <= month <= 12:
        raise HTTPException(status_code=422, detail="month must be 1-12")
    row = db.scalar(select(BudgetMonth).where(BudgetMonth.year == year, BudgetMonth.month == month))
    if payload.income_basis is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(BudgetMonth(year=year, month=month, income_basis=payload.income_basis))
    else:
        row.income_basis = payload.income_basis
    db.commit()
    return reports.budget_status(db, year, month)


@router.get("/history", response_model=list[BudgetMonthStatus])
def history(
    db: DbSession, current_user: CurrentUser, months: int = Query(default=12, ge=1, le=36)
) -> list[BudgetMonthStatus]:
    """The last N months, newest first."""
    return reports.budget_history(db, months)


# --------------------------------------------------------------------- funds


@router.get("/funds", response_model=FundsOverview)
def funds(db: DbSession, current_user: CurrentUser) -> FundsOverview:
    return reports.fund_overview(db)


@router.get("/moves", response_model=list[FundMoveRead])
def list_moves(
    db: DbSession,
    current_user: CurrentUser,
    bucket_id: int | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[FundMove]:
    stmt = select(FundMove).order_by(FundMove.moved_on.desc(), FundMove.id.desc()).limit(limit)
    if bucket_id is not None:
        stmt = stmt.where(
            or_(FundMove.from_bucket_id == bucket_id, FundMove.to_bucket_id == bucket_id)
        )
    return list(db.scalars(stmt).all())


@router.post("/moves", response_model=FundMoveRead, status_code=status.HTTP_201_CREATED)
def create_move(payload: FundMoveCreate, db: DbSession, current_user: CurrentUser) -> FundMove:
    """Cover one bucket from another, or add money to / take it out of one."""
    if payload.from_bucket_id is None and payload.to_bucket_id is None:
        raise HTTPException(status_code=422, detail="Pick at least one bucket")
    if payload.from_bucket_id == payload.to_bucket_id:
        raise HTTPException(status_code=422, detail="Pick two different buckets")
    source = _get(db, payload.from_bucket_id) if payload.from_bucket_id is not None else None
    target = _get(db, payload.to_bucket_id) if payload.to_bucket_id is not None else None

    entered = (target or source).currency  # type: ignore[union-attr]
    currency = payload.currency or entered
    amount = quantize_money(Decimal(payload.amount))
    note = payload.note
    if currency not in {b.currency for b in (source, target) if b is not None}:
        original = f"{currency} {amount:,.2f}"
        note = f"{note} ({original})" if note else original

    move = FundMove(
        moved_on=payload.moved_on or date.today(),
        from_bucket_id=payload.from_bucket_id,
        to_bucket_id=payload.to_bucket_id,
        from_amount=_today_convert(db, amount, currency, source.currency) if source else None,
        to_amount=_today_convert(db, amount, currency, target.currency) if target else None,
        note=note[:200] if note else None,
    )
    db.add(move)
    db.commit()
    db.refresh(move)
    return move


@router.delete("/moves/{move_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_move(move_id: int, db: DbSession, current_user: CurrentUser) -> Response:
    move = db.get(FundMove, move_id)
    if move is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Move not found")
    db.delete(move)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
