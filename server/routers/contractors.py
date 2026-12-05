"""ספר הגורמים החיצוניים - קבלנים ובעלי מקצוע שאינם משתמשים במערכת (קבלן תאורה, מודד...).

כל משתמש מחובר רואה את הרשימה (כדי לראות מי מבצע משימה); הוספה ועריכה - רק מנהלים.
גורם לא נמחק אלא מושבת, כדי לא לשבור משימות והיסטוריה שמצביעות עליו.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from constants import PERM_MANAGE_CONTRACTORS
from server.auth import get_current_user, require_permission
from server.db import get_db
from server.logging_setup import audit
from server.models import Contractor, User
from server.schemas import ContractorCreate, ContractorOut, ContractorUpdate

router = APIRouter(prefix="/contractors", tags=["contractors"])


def _out(c: Contractor) -> ContractorOut:
    return ContractorOut(id=c.id, name=c.name, trade=c.trade, phone=c.phone, notes=c.notes, is_active=c.is_active)


def _name_taken(db: Session, name: str, exclude_id=None) -> bool:
    query = db.query(Contractor).filter(Contractor.name == name)
    if exclude_id is not None:
        query = query.filter(Contractor.id != exclude_id)
    return db.query(query.exists()).scalar()


@router.get("/", response_model=list[ContractorOut])
def list_contractors(include_inactive: bool = False, _: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    query = db.query(Contractor).order_by(Contractor.name)
    if not include_inactive:
        query = query.filter(Contractor.is_active.is_(True))
    return [_out(c) for c in query]


@router.post("/", response_model=ContractorOut, status_code=201)
def create_contractor(req: ContractorCreate, user: User = Depends(require_permission(PERM_MANAGE_CONTRACTORS)),
                      db: Session = Depends(get_db)):
    if _name_taken(db, req.name):
        raise HTTPException(status_code=409, detail="Contractor name already exists")
    contractor = Contractor(name=req.name, trade=req.trade, phone=req.phone, notes=req.notes, is_active=True)
    db.add(contractor)
    db.commit()
    audit.info("Contractor created id=%s name=%s by=%s", contractor.id, contractor.name, user.username)
    return _out(contractor)


@router.patch("/{contractor_id}", response_model=ContractorOut)
def update_contractor(contractor_id: int, req: ContractorUpdate,
                      user: User = Depends(require_permission(PERM_MANAGE_CONTRACTORS)), db: Session = Depends(get_db)):
    contractor = db.get(Contractor, contractor_id)
    if contractor is None:
        raise HTTPException(status_code=404, detail="Contractor not found")
    fields = req.model_dump(exclude_unset=True)
    if "name" in fields:
        fields["name"] = (fields["name"] or "").strip()
        if not fields["name"]:
            raise HTTPException(status_code=422, detail="Name cannot be empty")
        if _name_taken(db, fields["name"], exclude_id=contractor.id):
            raise HTTPException(status_code=409, detail="Contractor name already exists")
    for name, value in fields.items():
        setattr(contractor, name, value)
    db.commit()
    return _out(contractor)
