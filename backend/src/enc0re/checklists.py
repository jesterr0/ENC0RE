"""Checklist permissions and Markdown task list import and export."""

import re
from dataclasses import dataclass

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from enc0re.models import Checklist, ChecklistItem, ChecklistMember, User

MAX_ITEMS = 10_000
MAX_DESCRIPTION = 2000
MAX_TITLE = 300
MAX_NOTE = 1000

TASK_PREFIX = re.compile(r"^(?:[-*+]\s+)?\[([ xX]?)\]\s*")
BULLET_PREFIX = re.compile(r"^[-*+]\s+")
SKIPPED_LINE = re.compile(r"^(?:#|>|-{3,}$|\*{3,}$|_{3,}$)")


@dataclass(frozen=True)
class Access:
    can_edit: bool
    can_manage: bool


def visible_lists(user: User):
    """Supply the same access rules to the index and every individual endpoint."""
    owner = aliased(User)
    group_list = Checklist.visibility == "group"
    can_manage = Checklist.owner_id == user.id
    if user.is_staff:
        can_manage = or_(can_manage, group_list, owner.id.is_(None), owner.role == "member")
    can_manage = func.coalesce(can_manage, False)
    can_edit = or_(can_manage, group_list, ChecklistMember.can_edit.is_(True))
    return (
        select(Checklist, owner.username, can_edit, can_manage)
        .outerjoin(owner, owner.id == Checklist.owner_id)
        .outerjoin(
            ChecklistMember,
            and_(ChecklistMember.checklist_id == Checklist.id, ChecklistMember.user_id == user.id),
        )
        .where(or_(can_edit, ChecklistMember.user_id.is_not(None)))
    )


def lock_list(db: Session, list_id: int, *, write: bool) -> None:
    # Take the parent lock before checking access. A waiting mutation then sees any
    # permission changes that committed while it waited. Readers share the lock.
    db.execute(select(Checklist.id).where(Checklist.id == list_id).with_for_update(read=not write))


def items_for(list_id: int):
    return (
        select(ChecklistItem)
        .where(ChecklistItem.checklist_id == list_id)
        .order_by(ChecklistItem.id)
    )


def parse_items(text: str, list_id: int) -> list[ChecklistItem]:
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line or SKIPPED_LINE.match(line):
            continue
        task = TASK_PREFIX.match(line)
        content = line[task.end() :] if task else BULLET_PREFIX.sub("", line, count=1)
        title, _, note = f" {content}".partition(" - ")
        title, note = title.strip(), note.strip()
        title = re.sub(r" (\\+)-(?= )", lambda match: f" {match[1][1:]}-", title)
        if not title:
            title, note = note, ""
        if title:
            items.append(
                ChecklistItem(
                    checklist_id=list_id,
                    title=title,
                    note=note,
                    done=bool(task and task[1].lower() == "x"),
                )
            )
    return items


def export_tasks(checklist: Checklist, items: list[ChecklistItem]) -> str:
    lines = [f"# {checklist.name}", ""]
    if checklist.description:
        lines.extend(f"> {line}" for line in checklist.description.splitlines())
        lines.append("")
    for item in items:
        title = re.sub(r" (\\*)-(?= )", lambda match: rf" \{match[1]}-", item.title)
        task = f"- [{'x' if item.done else ' '}] {title}"
        lines.append(f"{task} - {item.note}" if item.note else task)
    return "\n".join(lines) + "\n"
