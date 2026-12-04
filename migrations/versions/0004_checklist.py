"""צ'קליסט היררכי: תתי-משימות, תלויות, גורם מבצע (פנימי/חיצוני), הערת סטטוס, עלות בפועל.

מה המיגרציה עושה:
1. טבלת contractors - ספר הגורמים החיצוניים.
2. tasks: parent_id, position, performer_type, contractor_id, status_note, status_since, actual_cost.
   סיבת החסימה (blocked_reason/blocked_since) עוברת להערת הסטטוס, והעמודות הישנות נמחקות.
3. הסטטוסים עוברים לקודים באנגלית (גם ביומן האישי):
   ממתין -> not_started, בתהליך -> in_progress, חסום -> waiting_external, בוצע -> done
4. משימות קיימות נשארות שלבים ראשיים, ומקבלות סדר לפי דחיפות.
5. טבלאות task_dependencies (תלויות) ו-task_updates (היסטוריית עדכונים).

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import context, op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

STATUS_MAP = {"ממתין": "not_started", "בתהליך": "in_progress", "חסום": "waiting_external", "בוצע": "done"}


def _map_statuses(table, mapping):
    for old, new in mapping.items():
        op.execute(sa.text(f"UPDATE {table} SET status = :new WHERE status = :old")
                   .bindparams(new=new, old=old))


def upgrade():
    op.create_table(
        "contractors",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String, nullable=False, unique=True),
        sa.Column("trade", sa.String),
        sa.Column("phone", sa.String),
        sa.Column("notes", sa.Text),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
    )

    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("parent_id", sa.String))
        batch.add_column(sa.Column("position", sa.Integer, nullable=False, server_default="0"))
        batch.add_column(sa.Column("performer_type", sa.String, nullable=False, server_default="internal"))
        batch.add_column(sa.Column("contractor_id", sa.Integer))
        batch.add_column(sa.Column("status_note", sa.Text))
        batch.add_column(sa.Column("status_since", sa.Date))
        batch.add_column(sa.Column("actual_cost", sa.Numeric(12, 2)))
        batch.create_foreign_key("fk_tasks_parent_id", "tasks", ["parent_id"], ["id"], ondelete="CASCADE")
        batch.create_foreign_key("fk_tasks_contractor_id", "contractors", ["contractor_id"], ["id"],
                                 ondelete="SET NULL")
        batch.create_index("ix_tasks_parent_id", ["parent_id"])
        batch.create_index("ix_tasks_contractor_id", ["contractor_id"])

    # סיבת החסימה -> הערת הסטטוס; סטטוסים -> קודים
    op.execute("UPDATE tasks SET status_note = blocked_reason, status_since = blocked_since "
               "WHERE blocked_reason IS NOT NULL OR blocked_since IS NOT NULL")
    _map_statuses("tasks", STATUS_MAP)
    _map_statuses("personal_tasks", STATUS_MAP)

    with op.batch_alter_table("tasks") as batch:
        batch.drop_column("blocked_since")
        batch.drop_column("blocked_reason")

    # סדר התחלתי למשימות הקיימות: לפי דחיפות ואז לפי שם, בכל פרויקט בנפרד
    if not context.is_offline_mode():
        conn = op.get_bind()
        rows = conn.execute(sa.text("SELECT id, project_id FROM tasks "
                                    "ORDER BY project_id, priority DESC, title")).fetchall()
        counters = {}
        for task_id, project_id in rows:
            position = counters.get(project_id, 0)
            counters[project_id] = position + 1
            conn.execute(sa.text("UPDATE tasks SET position = :p WHERE id = :i"), {"p": position, "i": task_id})

    op.create_table(
        "task_dependencies",
        sa.Column("task_id", sa.String, sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("depends_on_id", sa.String, sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_table(
        "task_updates",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.String, sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", sa.DateTime, nullable=False),
        sa.Column("by", sa.String, nullable=False),
        sa.Column("old_status", sa.String),
        sa.Column("new_status", sa.String),
        sa.Column("note", sa.Text),
        sa.Column("cost", sa.Numeric(12, 2)),
        sa.Column("override_reason", sa.Text),
    )
    op.create_index("ix_task_updates_task_id", "task_updates", ["task_id"])


def downgrade():
    op.drop_index("ix_task_updates_task_id", table_name="task_updates")
    op.drop_table("task_updates")
    op.drop_table("task_dependencies")

    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("blocked_reason", sa.String))
        batch.add_column(sa.Column("blocked_since", sa.Date))
    # רק משימות שממתינות לגורם חיצוני חוזרות להיות "חסום" עם סיבה; תתי-משימות הופכות למשימות ראשיות
    op.execute("UPDATE tasks SET blocked_reason = COALESCE(status_note, '-'), blocked_since = status_since "
               "WHERE status = 'waiting_external'")
    op.execute("UPDATE tasks SET parent_id = NULL")
    _map_statuses("tasks", {new: old for old, new in STATUS_MAP.items()})
    _map_statuses("personal_tasks", {new: old for old, new in STATUS_MAP.items()})

    with op.batch_alter_table("tasks") as batch:
        batch.drop_index("ix_tasks_contractor_id")
        batch.drop_index("ix_tasks_parent_id")
        batch.drop_constraint("fk_tasks_contractor_id", type_="foreignkey")
        batch.drop_constraint("fk_tasks_parent_id", type_="foreignkey")
        for column in ["actual_cost", "status_since", "status_note", "contractor_id", "performer_type",
                       "position", "parent_id"]:
            batch.drop_column(column)
    op.drop_table("contractors")
