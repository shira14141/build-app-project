"""מודלים של מסד הנתונים. שינוי במבנה = מיגרציה חדשה בתיקייה migrations/versions."""
from sqlalchemy import JSON, Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import backref, relationship

from constants import PERFORMER_INTERNAL, STATUS_NOT_STARTED
from server.db import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(String, nullable=False)
    must_change_password = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)


class ProjectMember(Base):
    __tablename__ = "project_members"
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    username = Column(String, ForeignKey("users.username", ondelete="CASCADE"), primary_key=True)


class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    name = Column(String, index=True)
    initial_budget = Column(Float)
    members = relationship("ProjectMember", cascade="all, delete-orphan")
    tasks = relationship("Task", back_populates="project", cascade="all, delete-orphan")
    expenses = relationship("Expense", back_populates="project", cascade="all, delete-orphan")
    files = relationship("File", back_populates="project", cascade="all, delete-orphan")
    work_logs = relationship("WorkLog", back_populates="project", cascade="all, delete-orphan")

    @property
    def member_names(self):
        return [m.username for m in self.members]


class Contractor(Base):
    """ספר הגורמים החיצוניים (קבלן תאורה, מודד...) - משותף לכל אזורי העבודה."""
    __tablename__ = "contractors"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False, unique=True)
    trade = Column(String)      # תחום: תאורה, מדידות, חשמל...
    phone = Column(String)
    notes = Column(Text)
    is_active = Column(Boolean, nullable=False, default=True)


class Task(Base):
    """משימה בצ'קליסט. parent_id ריק = שלב ראשי; עד MAX_TASK_DEPTH רמות.
    לסטטוס של משימה עם תתי-משימות אין משמעות - הוא מחושב מתתי-המשימות (server/checklist.py)."""
    __tablename__ = "tasks"
    id = Column(String, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), index=True)
    parent_id = Column(String, ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    position = Column(Integer, nullable=False, default=0)   # הסדר בין משימות אחיות
    title = Column(String)
    assigned_to = Column(String)        # אחראי פנימי (משתמש) - אופציונלי
    performer_type = Column(String, nullable=False, default=PERFORMER_INTERNAL)
    contractor_id = Column(Integer, ForeignKey("contractors.id", ondelete="SET NULL"), index=True)
    priority = Column(Integer)
    status = Column(String, default=STATUS_NOT_STARTED)
    status_note = Column(Text)          # הערת הסטטוס העדכנית מול הגורם האחראי
    status_since = Column(Date)         # מתי הסטטוס הנוכחי התחיל
    actual_cost = Column(Numeric(12, 2))
    project = relationship("Project", back_populates="tasks")
    contractor = relationship("Contractor")
    # ה-ORM מוחק תתי-משימות לפני משימת האב (חשוב למחיקת פרויקט ולמחיקת שלב)
    children = relationship("Task", cascade="all, delete-orphan", order_by="Task.position",
                            backref=backref("parent", remote_side=[id]))


class TaskDependency(Base):
    """task_id יכולה להתחיל רק אחרי ש-depends_on_id הושלמה."""
    __tablename__ = "task_dependencies"
    task_id = Column(String, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    depends_on_id = Column(String, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)


class TaskUpdate(Base):
    """היסטוריית עדכונים של משימה: סטטוס, הערה, עלות, ועקיפת תלות."""
    __tablename__ = "task_updates"
    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String, ForeignKey("tasks.id", ondelete="CASCADE"), index=True, nullable=False)
    at = Column(DateTime, nullable=False)
    by = Column(String, nullable=False)
    old_status = Column(String)
    new_status = Column(String)
    note = Column(Text)
    cost = Column(Numeric(12, 2))       # העלות אחרי העדכון, אם השתנתה
    override_reason = Column(Text)      # אם התחילו לפני שהתלויות הושלמו


class Expense(Base):
    __tablename__ = "expenses"
    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id"), index=True)
    catalog_id = Column(String)
    title = Column(String)
    final_price = Column(Float)
    project = relationship("Project", back_populates="expenses")


class File(Base):
    """מטא-דאטה של קובץ. התוכן עצמו שמור בדיסק (UPLOAD_DIR / storage_path), לא במסד."""
    __tablename__ = "files"
    id = Column(String, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), index=True)
    filename = Column(String)
    uploaded_by = Column(String)
    storage_path = Column(String)
    size = Column(Integer)
    content_type = Column(String)
    # תמונה שצורפה לדיווח יומן עבודה (אחרת - קובץ רגיל של הפרויקט)
    work_log_id = Column(Integer, ForeignKey("work_logs.id", ondelete="SET NULL"), index=True)
    project = relationship("Project", back_populates="files")


class WorkLog(Base):
    """דיווח יומי מהאתר: מזג אוויר, צוותים, מה בוצע ועיכובים."""
    __tablename__ = "work_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id"), index=True, nullable=False)
    log_date = Column(Date, nullable=False, index=True)
    author = Column(String, nullable=False)
    weather = Column(String)
    crew = Column(JSON, nullable=False, default=list)   # [{"name": "...", "workers": 3}, ...]
    work_done = Column(Text, nullable=False)
    issues = Column(Text)
    created_at = Column(DateTime, nullable=False)
    project = relationship("Project", back_populates="work_logs")


class PersonalTask(Base):
    __tablename__ = "personal_tasks"
    id = Column(String, primary_key=True)
    title = Column(String)
    assigned_to = Column(String, index=True)
    priority = Column(Integer)
    status = Column(String, default=STATUS_NOT_STARTED)
    date = Column(String, default="")
