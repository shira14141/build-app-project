"""תצוגת הצ'קליסט ההיררכי בדף אזור עבודה: שלבים ← משימות ← תתי-משימות.

- כל שלב הוא אזור מתקפל עם התקדמות, עלות (למנהלים) ונעילה 🔒 אם הוא מחכה לשלב קודם.
- במשימה בלי תתי-משימות: כפתורי סטטוס בלחיצה אחת, וכפתור ✏️ שפותח חלון עדכון
  (סטטוס, הערה מול הגורם האחראי, עלות, מבצע, היסטוריה).
- מצב "עריכת מבנה" (למנהלים): הוספה, סידור למעלה/למטה, העברה, תלויות ומחיקה.
חלונות העדכון הם st.dialog - נבנים רק כשפותחים אותם, כך שגם צ'קליסט ארוך נטען מהר.
"""
import streamlit as st

import api
import ui
from constants import (CHECKLIST_TEMPLATES, MAX_TASK_DEPTH, PERFORMER_EXTERNAL, PERFORMER_INTERNAL,
                       PERFORMER_LABELS, PERM_MANAGE_COSTS, PERM_MANAGE_CONTRACTORS, PERM_MANAGE_TASKS,
                       PERM_OVERRIDE_DEPENDENCIES, STATUS_DONE, STATUS_IN_PROGRESS, STATUS_NOT_STARTED, STATUSES)

STAGE_ICONS = {STATUS_DONE: "✅", "in_progress": "🔨", "waiting_external": "⏳", STATUS_NOT_STARTED: "⚪"}
NO_ONE = "—"


# =========================================================
# עזרים על עץ הצ'קליסט (בלי Streamlit - נבדקים ישירות בבדיקות)
# =========================================================
def flatten(nodes, parent_id=None):
    """כל הצמתים בעץ, לפי הסדר, עם מזהה האב."""
    for node in nodes:
        yield node, parent_id
        yield from flatten(node["children"], node["id"])


def subtree_height(node):
    return 1 + max((subtree_height(c) for c in node["children"]), default=0)


def descendants_ids(node):
    return {n["id"] for n, _ in flatten(node["children"])}


def ancestors_ids(nodes, node_id):
    parents = {n["id"]: parent for n, parent in flatten(nodes)}
    result, current = [], parents.get(node_id)
    while current:
        result.append(current)
        current = parents.get(current)
    return result


def move_targets(nodes, node):
    """לאן אפשר להעביר משימה: (מזהה אב או None לשלב ראשי, תווית), בלי לעבור 3 רמות ובלי לתוך עצמה."""
    height = subtree_height(node)
    blocked = {node["id"], *descendants_ids(node)}
    targets = [(None, "שלב ראשי")] if height <= MAX_TASK_DEPTH else []
    for candidate, _ in flatten(nodes):
        if candidate["id"] in blocked:
            continue
        if candidate["depth"] + height <= MAX_TASK_DEPTH:
            label = " › ".join([*candidate["path"], candidate["title"]])
            targets.append((candidate["id"], label))
    return targets


def dependency_candidates(nodes, node):
    """במה המשימה יכולה להיות תלויה: כל משימה אחרת, חוץ ממשימות האב ותתי-המשימות שלה."""
    excluded = {node["id"], *descendants_ids(node), *ancestors_ids(nodes, node["id"])}
    return [(n["id"], " › ".join([*n["path"], n["title"]])) for n, _ in flatten(nodes) if n["id"] not in excluded]


def stage_label(stage, show_costs):
    parts = [f"{STAGE_ICONS.get(stage['status'], '⚪')} {stage['title']}"]
    if stage["leaves"]:
        parts.append(f"{stage['done_leaves']}/{stage['leaves']}")
    if show_costs and stage.get("total_cost"):
        parts.append(ui.money(stage["total_cost"]))
    label = " · ".join(parts)
    return f"🔒 {label}" if stage["locked"] and stage["status"] == STATUS_NOT_STARTED else label


# =========================================================
# נתונים לחלונות: שותפים וגורמים חיצוניים
# =========================================================
def _contractors():
    items, error = ui.load(api.get_contractors)
    return items or [], error


def _contractor_label(contractors):
    names = {c["id"]: f"{c['name']}" + (f" ({c['trade']})" if c.get("trade") else "") for c in contractors}
    return lambda cid: names.get(cid, NO_ONE)


def _people_fields(members, contractors, node=None):
    """שדות 'מי מבצע' בתוך טופס: סוג מבצע, אחראי פנימי, גורם חיצוני (או גורם חדש)."""
    performer = st.radio("מי מבצע", [PERFORMER_INTERNAL, PERFORMER_EXTERNAL], horizontal=True,
                         format_func=lambda p: {"internal": "🏠 צוות פנימי (ביצוע עצמי)",
                                                "external": "🏗️ גורם חיצוני"}[p],
                         index=1 if node and node["performer_type"] == PERFORMER_EXTERNAL else 0)
    member_options = [None, *members]
    assigned = st.selectbox("אחראי פנימי (לא חובה)", member_options, format_func=lambda m: m or NO_ONE,
                            index=member_options.index(node["assigned_to"])
                            if node and node.get("assigned_to") in member_options else 0)
    contractor_ids = [None, *[c["id"] for c in contractors]]
    contractor = st.selectbox("גורם חיצוני", contractor_ids, format_func=_contractor_label(contractors),
                              index=contractor_ids.index(node["contractor_id"])
                              if node and node.get("contractor_id") in contractor_ids else 0,
                              help="רלוונטי כשהמבצע הוא גורם חיצוני")
    new_name, new_trade = "", ""
    if ui.can(PERM_MANAGE_CONTRACTORS):
        c1, c2 = st.columns(2)
        new_name = c1.text_input("או גורם חדש – שם", placeholder="למשל: א.ב. תאורה")
        new_trade = c2.text_input("תחום", placeholder="תאורה / מדידות / חשמל")
    return performer, assigned, contractor, new_name.strip(), new_trade.strip()


def _resolve_contractor(performer, contractor, new_name, new_trade):
    """מחזיר (contractor_id, שגיאה). יוצר גורם חדש אם הוקלד שם."""
    if performer != PERFORMER_EXTERNAL:
        return None, None
    if new_name:
        created, error = ui.load(api.create_contractor, new_name, new_trade or None)
        return (created["id"], None) if created else (None, error)
    if contractor is None:
        return None, "למבצע חיצוני צריך לבחור גורם מהרשימה או להקליד שם של גורם חדש."
    return contractor, None


# =========================================================
# חלונות (dialogs)
# =========================================================
@st.dialog("עדכון משימה", width="medium")
def update_dialog(node, project):
    pid = project["id"]
    st.markdown(f"**{node['title']}**")
    if node["path"]:
        st.caption(" › ".join(node["path"]))
    manage, costs = ui.can(PERM_MANAGE_TASKS), ui.can(PERM_MANAGE_COSTS)
    disabled_reason = ui.status_disabled_reason(node)
    contractors, contractors_error = _contractors() if manage else ([], None)
    if contractors_error:
        st.warning(f"לא ניתן לטעון את הגורמים החיצוניים: {contractors_error}")

    with st.form(f"update_form_{node['id']}"):
        status = node["status"]
        if node["is_leaf"]:
            status = st.selectbox("סטטוס", STATUSES, index=STATUSES.index(node["status"]),
                                  format_func=ui.status_label, disabled=bool(disabled_reason),
                                  help=disabled_reason)
        else:
            st.caption(f"סטטוס (מחושב מתתי-המשימות): {ui.status_label(node['status'])}")
        note = st.text_area("הערת סטטוס", value=node.get("status_note") or "", max_chars=2000,
                            placeholder="מה המצב מול הגורם האחראי? למשל: המודד מגיע ביום ג'")
        cost = None
        if costs:
            cost = st.number_input("עלות בפועל (₪)", min_value=0.0, step=100.0, value=node.get("actual_cost"),
                                   placeholder="עדיין לא הוזנה",
                                   help="אפשר לעדכן לקראת הסיום או בסיום. בשלב - עלות כללית לשלב, "
                                        "בנוסף לעלויות המשימות שבתוכו.")
        title, people = node["title"], None
        if manage:
            with st.expander("פרטי המשימה ומי מבצע"):
                title = st.text_input("כותרת", value=node["title"], max_chars=200)
                people = _people_fields(project["members"], contractors, node)
        submitted = st.form_submit_button("שמירה", type="primary", use_container_width=True)

    if submitted:
        fields = {}
        if node["is_leaf"] and status != node["status"]:
            fields["status"] = status
        if note.strip() != (node.get("status_note") or ""):
            fields["status_note"] = note.strip() or None
        if costs and cost != node.get("actual_cost"):
            fields["actual_cost"] = cost
        if manage:
            if not title.strip():
                st.error("יש למלא כותרת.")
                return
            if title.strip() != node["title"]:
                fields["title"] = title.strip()
            performer, assigned, contractor, new_name, new_trade = people
            contractor_id, error = _resolve_contractor(performer, contractor, new_name, new_trade)
            if error:
                st.error(error)
                return
            for name, value in (("performer_type", performer), ("assigned_to", assigned),
                                ("contractor_id", contractor_id)):
                if value != node.get(name):
                    fields[name] = value
        if not fields:
            st.info("לא בוצעו שינויים.")
            return
        _, error = ui.load(api.update_task, pid, node["id"], **fields)
        if error:
            st.error(error)
            return
        ui.flash("success", "המשימה עודכנה.")
        st.rerun()

    # התחלה למרות תלות שלא הושלמה - רק מנהל, עם סיבה
    if node["is_leaf"] and node["locked"] and node["status"] == STATUS_NOT_STARTED \
            and ui.can(PERM_OVERRIDE_DEPENDENCIES):
        with st.expander("🔓 להתחיל בכל זאת"):
            st.caption("המשימה ממתינה ל: " + ", ".join(node["waiting_for"]) + ". הסיבה תירשם בהיסטוריה.")
            reason = st.text_input("למה מתחילים לפני שהשלב הקודם הסתיים?", key=f"override_{node['id']}")
            if st.button("התחל עכשיו", key=f"override_btn_{node['id']}"):
                if not reason.strip():
                    st.warning("יש לכתוב סיבה.")
                else:
                    _, error = ui.load(api.update_task, pid, node["id"], status=STATUS_IN_PROGRESS,
                                       override_reason=reason.strip())
                    if error:
                        st.error(error)
                    else:
                        ui.flash("success", "המשימה התחילה.")
                        st.rerun()

    with st.expander("🕓 היסטוריה"):
        history, error = ui.load(api.get_task_history, pid, node["id"])
        if error:
            st.error(error)
        elif not history:
            st.caption("אין עדיין עדכונים.")
        for item in history or []:
            parts = [item["at"][:16].replace("T", " "), item["by"]]
            if item.get("new_status"):
                parts.append(f"{ui.status_label(item.get('old_status'))} ← {ui.status_label(item['new_status'])}"
                             if item.get("old_status") else ui.status_label(item["new_status"]))
            if item.get("cost") is not None:
                parts.append(f"עלות: {ui.money(item['cost'])}")
            st.markdown(" · ".join(parts))
            if item.get("note"):
                st.caption(f"📝 {item['note']}")
            if item.get("override_reason"):
                st.caption(f"🔓 התחלה לפני סיום התלויות: {item['override_reason']}")


@st.dialog("הוספה לצ'קליסט", width="medium")
def add_dialog(project, parent=None, previous_stage=None):
    """parent=None - שלב חדש; אחרת - משימה/תת-משימה תחת parent."""
    pid = project["id"]
    st.markdown(f"תחת: **{' › '.join([*parent['path'], parent['title']])}**" if parent else "**שלב חדש**")
    contractors, error = _contractors()
    if error:
        st.warning(f"לא ניתן לטעון את הגורמים החיצוניים: {error}")
    with st.form("add_task_form"):
        title = st.text_input("כותרת", max_chars=200,
                              placeholder="למשל: תאורה" if parent else "למשל: שלב 4 – ריצוף")
        after_previous = False
        if parent is None and previous_stage:
            after_previous = st.checkbox(f"מתחיל רק אחרי שהשלב '{previous_stage['title']}' הסתיים", value=True)
        performer, assigned, contractor, new_name, new_trade = _people_fields(project["members"], contractors)
        priority = st.slider("דחיפות", 1, 5, 3)
        submitted = st.form_submit_button("הוספה", type="primary", use_container_width=True)
    if not submitted:
        return
    if not title.strip():
        st.error("יש למלא כותרת.")
        return
    contractor_id, error = _resolve_contractor(performer, contractor, new_name, new_trade)
    if error:
        st.error(error)
        return
    _, error = ui.load(api.add_task, pid, title.strip(), parent["id"] if parent else None, assigned, priority,
                       performer, contractor_id, [previous_stage["id"]] if after_previous else [])
    if error:
        st.error(error)
        return
    ui.flash("success", f"'{title.strip()}' נוסף.")
    st.rerun()


@st.dialog("עריכת מבנה", width="medium")
def structure_dialog(node, project, nodes):
    pid = project["id"]
    st.markdown(f"**{node['title']}**")

    st.markdown("##### 📦 העברה")
    targets = move_targets(nodes, node)
    target_ids = [t for t, _ in targets]
    labels = dict(targets)
    current_parent = next((parent for n, parent in flatten(nodes) if n["id"] == node["id"]), None)
    new_parent = st.selectbox("להעביר אל", target_ids, format_func=lambda t: labels[t],
                              index=target_ids.index(current_parent) if current_parent in target_ids else 0)
    if st.button("העבר", key=f"move_{node['id']}"):
        if new_parent == current_parent:
            st.info("המשימה כבר נמצאת שם.")
        else:
            siblings = next((n["children"] for n, _ in flatten(nodes) if n["id"] == new_parent), nodes) \
                if new_parent else nodes
            _, error = ui.load(api.move_task, pid, node["id"], new_parent, len(siblings))
            if error:
                st.error(error)
            else:
                ui.flash("success", "המשימה הועברה.")
                st.rerun()

    st.markdown("##### 🔗 תלויות")
    st.caption("המשימה (וכל מה שתחתיה) תתחיל רק אחרי שהמשימות שנבחרו כאן יושלמו.")
    candidates = dependency_candidates(nodes, node)
    candidate_labels = dict(candidates)
    current = [d for d in node["depends_on"] if d in candidate_labels]
    chosen = st.multiselect("ממתין ל", [c for c, _ in candidates], default=current,
                            format_func=lambda c: candidate_labels[c], key=f"deps_{node['id']}",
                            placeholder="בחר משימות שצריכות להסתיים קודם")
    if st.button("שמור תלויות", key=f"save_deps_{node['id']}"):
        errors = []
        for dep in set(chosen) - set(current):
            _, error = ui.load(api.add_dependency, pid, node["id"], dep)
            if error:
                errors.append(f"{candidate_labels[dep]}: {error}")
        for dep in set(current) - set(chosen):
            _, error = ui.load(api.remove_dependency, pid, node["id"], dep)
            if error:
                errors.append(f"{candidate_labels[dep]}: {error}")
        if errors:
            for message in errors:
                st.error(message)
        else:
            ui.flash("success", "התלויות עודכנו.")
            st.rerun()

    st.markdown("##### 🗑️ מחיקה")
    count = len(descendants_ids(node))
    warning = f"יימחקו גם {count} המשימות שתחתיה." if count else ""
    confirm = st.checkbox(f"כן, למחוק את '{node['title']}'. {warning} אי אפשר לבטל.", key=f"confirm_del_{node['id']}")
    if st.button("מחק", key=f"delete_{node['id']}", type="primary", disabled=not confirm):
        _, error = ui.load(api.delete_task, pid, node["id"])
        if error:
            st.error(error)
        else:
            ui.flash("success", "נמחק.")
            st.rerun()


# =========================================================
# תצוגה
# =========================================================
def _move_buttons(node, siblings, index, pid, parent_id):
    # בלי st.columns: בטלפון עמודות נערמות זו על זו; הקורא כבר נמצא בתוך שורה אופקית שנשברת יפה
    st.button("⬆️", key=f"up_{node['id']}", help="למעלה", disabled=index == 0, on_click=ui.action,
              args=(api.move_task, pid, node["id"], parent_id, index - 1))
    st.button("⬇️", key=f"down_{node['id']}", help="למטה", disabled=index == len(siblings) - 1,
              on_click=ui.action, args=(api.move_task, pid, node["id"], parent_id, index + 1))


def _edit_row(node, siblings, index, ctx, parent_id, can_add_child):
    """שורת כפתורי מבנה (רק במצב עריכת מבנה)."""
    with st.container(horizontal=True, vertical_alignment="center"):
        _move_buttons(node, siblings, index, ctx["pid"], parent_id)
        if can_add_child and st.button("➕ תת-משימה", key=f"add_child_{node['id']}"):
            add_dialog(ctx["project"], parent=node)
        if st.button("⚙️ מבנה", key=f"struct_{node['id']}"):
            structure_dialog(node, ctx["project"], ctx["nodes"])


def render_leaf(node, siblings, index, ctx, parent_id):
    with st.container(border=True):
        st.markdown(ui.task_label(node, show_assignee=True))
        if node["status"] == "waiting_external":
            st.warning(ui.blocked_text(node))
        elif node.get("status_note"):
            st.caption(f"📝 {node['status_note']}")
        if ctx["costs"] and node.get("actual_cost") is not None:
            st.caption(f"💰 {ui.money(node['actual_cost'])}")
        disabled_reason = ui.status_disabled_reason(node)
        if disabled_reason and disabled_reason.startswith("🔒"):
            st.caption(disabled_reason)
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.status_buttons(node["status"], f"cl_{node['id']}", api.set_task_status, ctx["pid"], node["id"],
                              disabled=disabled_reason or False, blocking_id=node["id"])
            if st.button("✏️", key=f"upd_{node['id']}", help="עדכון: סטטוס, הערה, עלות, מבצע והיסטוריה"):
                update_dialog(node, ctx["project"])
        if st.session_state.get(ui.BLOCKING_KEY) == node["id"]:
            ui.waiting_note_form(node, ctx["pid"], "cl")
        if ctx["edit"]:
            _edit_row(node, siblings, index, ctx, parent_id, can_add_child=node["depth"] < MAX_TASK_DEPTH)


def render_group(node, siblings, index, ctx, parent_id):
    """משימה עם תתי-משימות (למשל 'תאורה' עם 4 תתי-משימות) בתוך שלב."""
    head, button = st.columns([6, 1], vertical_alignment="center")
    label = f"{STAGE_ICONS.get(node['status'], '⚪')} **{node['title']}** · {node['done_leaves']}/{node['leaves']}"
    if node["performer_type"] == PERFORMER_EXTERNAL or node.get("assigned_to"):
        label += f" · {ui.performer_text(node)}"
    if ctx["costs"] and node.get("total_cost"):
        label += f" · {ui.money(node['total_cost'])}"
    head.markdown(("🔒 " if node["locked"] and node["status"] == STATUS_NOT_STARTED else "") + label)
    if button.button("✏️", key=f"upd_{node['id']}", help="הערה, עלות ופרטים"):
        update_dialog(node, ctx["project"])
    if node.get("status_note"):
        st.caption(f"📝 {node['status_note']}")
    if ctx["edit"]:
        _edit_row(node, siblings, index, ctx, parent_id, can_add_child=node["depth"] < MAX_TASK_DEPTH)
    with st.container(key=f"indent-{node['id']}"):
        render_children(node, ctx)


def render_children(parent, ctx):
    children = parent["children"]
    for i, child in enumerate(children):
        if child["is_leaf"]:
            render_leaf(child, children, i, ctx, parent["id"])
        else:
            render_group(child, children, i, ctx, parent["id"])


def render_stage(stage, index, ctx, expanded):
    with st.expander(stage_label(stage, ctx["costs"]), expanded=expanded):
        if stage["locked"] and stage["status"] == STATUS_NOT_STARTED:
            st.info("🔒 השלב יתחיל אחרי: " + ", ".join(stage["waiting_for"]))
        if stage["leaves"] and not stage["is_leaf"]:
            st.progress(stage["progress_pct"] / 100)
        if stage.get("status_note"):
            st.caption(f"📝 {stage['status_note']}")
        if stage["is_leaf"]:
            # שלב בלי תתי-משימות מתנהג כמו משימה רגילה
            render_leaf(stage, ctx["nodes"], index, ctx, None)
            return
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("✏️ עדכון שלב", key=f"upd_{stage['id']}", help="הערה, עלות כללית לשלב ופרטים"):
                update_dialog(stage, ctx["project"])
            if ctx["edit"]:
                _move_buttons(stage, ctx["nodes"], index, ctx["pid"], None)
                if st.button("➕ משימה", key=f"add_child_{stage['id']}"):
                    add_dialog(ctx["project"], parent=stage)
                if st.button("⚙️ מבנה", key=f"struct_{stage['id']}"):
                    structure_dialog(stage, ctx["project"], ctx["nodes"])
        render_children(stage, ctx)


def render(project):
    pid = project["id"]
    data, error = ui.load(api.get_checklist, pid)
    if error:
        st.error(f"לא ניתן לטעון את הצ'קליסט: {error}")
        return
    manage, costs = ui.can(PERM_MANAGE_TASKS), ui.can(PERM_MANAGE_COSTS)
    nodes = data["nodes"]
    ctx = {"pid": pid, "project": project, "nodes": nodes, "costs": costs, "edit": False}

    if data["leaves"]:
        text = f"{data['done_leaves']}/{data['leaves']} משימות הושלמו"
        if costs and data.get("total_cost"):
            text += f" · עלות בפועל {ui.money(data['total_cost'])}"
        st.progress(data["progress_pct"] / 100, text=text)

    if manage:
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("➕ שלב חדש", key=f"add_stage_{pid}"):
                add_dialog(project, previous_stage=nodes[-1] if nodes else None)
            ctx["edit"] = st.toggle("🛠️ עריכת מבנה", key=f"structure_mode_{pid}",
                                    help="סידור, העברה, תלויות ומחיקה של שלבים ומשימות")

    if not nodes:
        st.info("אין עדיין משימות באזור הזה.")
        if manage:
            for key, template in CHECKLIST_TEMPLATES.items():
                st.button(f"🛣️ צור צ'קליסט מתבנית '{template['label']}'", key=f"template_{key}_{pid}",
                          on_click=ui.action, args=(api.apply_template, pid, key),
                          kwargs={"success": "הצ'קליסט נוצר מהתבנית."})
        return

    # השלב הפתוח הראשון פתוח; שלבים שהושלמו ושלבים נעולים - מקופלים (פחות עומס, במיוחד בטלפון)
    first_open = next((i for i, n in enumerate(nodes) if n["status"] != STATUS_DONE), None)
    for i, stage in enumerate(nodes):
        render_stage(stage, i, ctx, expanded=(i == first_open) or ctx["edit"])
