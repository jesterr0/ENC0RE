"""Member labels: definitions (managers), assignment (managers), and the
username map every member's browser loads once (docs/scope/member-labels.md)."""

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from enc0re import activity
from enc0re.labels import (
    ICONS,
    MAX_LABELS,
    MAX_PER_MEMBER,
    LabelError,
    assignments,
    create_label,
    is_policy_label,
    labels,
    lock_labels,
    member_counts,
    member_labels,
    reorder,
    set_member_labels,
    update_label,
    username_map,
)
from enc0re.models import MemberLabel, User
from enc0re.web.deps import CurrentUser, Db, Manager, lock_staff_access, require_admin
from enc0re.web.routes.members import AssignmentOut

router = APIRouter(tags=["labels"])


class LabelOut(BaseModel):
    id: int
    slug: str
    name: str
    color: str
    icon: str | None
    colors_name: bool
    visible: bool
    position: int
    # Contribution (part 2): a minimum override, or exempt.
    min_points: float | None
    exempt: bool
    # Forum: members with this label moderate it (docs/scope/forum.md).
    forum_moderator: bool
    # Managers only; 0 for members.
    member_count: int = 0


class LabelsOut(BaseModel):
    labels: list[LabelOut]
    # Username → label IDs in display order.
    members: dict[str, list[int]]
    icons: list[str]
    max_labels: int
    max_per_member: int


class LabelIn(BaseModel):
    name: str = Field(max_length=200)
    color: str = Field(max_length=20)
    icon: str | None = None
    colors_name: bool = False
    visible: bool = True
    min_points: float | None = None
    exempt: bool = False
    forum_moderator: bool = False


class LabelPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    color: str | None = Field(default=None, max_length=20)
    icon: str | None = None
    colors_name: bool | None = None
    visible: bool | None = None
    min_points: float | None = None
    exempt: bool | None = None
    forum_moderator: bool | None = None


class OrderIn(BaseModel):
    ids: list[int] = Field(max_length=MAX_LABELS)


class MemberLabelsIn(BaseModel):
    label_ids: list[int] = Field(max_length=64)


def _fail(exc: LabelError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


def label_out(label: MemberLabel, count: int = 0) -> LabelOut:
    return LabelOut(
        id=label.id,
        slug=label.slug,
        name=label.name,
        color=label.color,
        icon=label.icon,
        colors_name=label.colors_name,
        visible=label.visible,
        position=label.position,
        min_points=float(label.min_points) if label.min_points is not None else None,
        exempt=label.exempt,
        forum_moderator=label.forum_moderator,
        member_count=count,
    )


@router.get("/labels", response_model=LabelsOut)
def get_labels(db: Db, user: CurrentUser) -> LabelsOut:
    """Definitions plus username → label IDs, filtered to what the caller may see.
    Lists carry bare usernames, so the browser fetches this once, like avatars."""
    manager = user.is_staff
    counts = member_counts(db) if manager else {}
    return LabelsOut(
        labels=[label_out(x, counts.get(x.id, 0)) for x in labels(db, include_hidden=manager)],
        members=username_map(db, include_hidden=manager),
        icons=list(ICONS),
        max_labels=MAX_LABELS,
        max_per_member=MAX_PER_MEMBER,
    )


def _get(db: Db, label_id: int) -> MemberLabel:
    label = db.get(MemberLabel, label_id)
    if label is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such label.")
    return label


LABEL_FIELDS = (
    "name",
    "color",
    "icon",
    "colors_name",
    "visible",
    "min_points",
    "exempt",
    "forum_moderator",
)


@router.post("/labels", response_model=LabelOut, status_code=status.HTTP_201_CREATED)
def add_label(body: LabelIn, db: Db, manager: Manager) -> LabelOut:
    if body.forum_moderator or body.exempt or body.min_points is not None:
        lock_staff_access(db, manager)
        require_admin(manager)
    try:
        label = create_label(db, **body.model_dump())
    except LabelError as exc:
        raise _fail(exc) from None
    db.flush()
    activity.record(db, manager, "label.created", ("label", label.id, label.name))
    db.commit()
    return label_out(label)


@router.patch("/labels/{label_id}", response_model=LabelOut)
def edit_label(label_id: int, body: LabelPatch, db: Db, manager: Manager) -> LabelOut:
    lock_staff_access(db, manager)
    lock_labels(db)
    label = _get(db, label_id)
    before = {k: getattr(label, k) for k in LABEL_FIELDS}
    fields = body.model_dump(exclude_unset=True)
    # null clears only the nullable fields.
    fields = {k: v for k, v in fields.items() if v is not None or k in ("icon", "min_points")}
    if is_policy_label(label) or any(
        fields.get(key, before[key]) != before[key]
        for key in ("forum_moderator", "exempt", "min_points")
    ):
        require_admin(manager)
    try:
        update_label(db, label, **fields)
    except LabelError as exc:
        raise _fail(exc) from None
    diff = activity.changes(before, {k: getattr(label, k) for k in LABEL_FIELDS})
    if diff:
        activity.record(db, manager, "label.edited", ("label", label.id, label.name), changes=diff)
    db.commit()
    return label_out(label, member_counts(db).get(label.id, 0))


@router.delete("/labels/{label_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_label(label_id: int, db: Db, manager: Manager) -> None:
    """Removes the label from every member who has it."""
    lock_staff_access(db, manager)
    lock_labels(db)
    label = _get(db, label_id)
    if is_policy_label(label):
        require_admin(manager)
    activity.record(db, manager, "label.deleted", ("label", label.id, label.name))
    db.delete(label)
    db.commit()


@router.put("/labels/order", status_code=status.HTTP_204_NO_CONTENT)
def order_labels(body: OrderIn, db: Db, manager: Manager) -> None:
    try:
        reorder(db, body.ids)
    except LabelError as exc:
        raise _fail(exc) from None
    activity.record(db, manager, "label.reordered")
    db.commit()


@router.put("/members/{user_id}/labels", response_model=list[AssignmentOut])
def put_member_labels(
    user_id: int, body: MemberLabelsIn, db: Db, manager: Manager
) -> list[AssignmentOut]:
    lock_staff_access(db, manager)
    lock_labels(db)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    current = member_labels(db, user.id, include_hidden=True)
    if not manager.is_admin:
        if user.is_staff:
            require_admin(manager)
        changed = {label.id for label in current}.symmetric_difference(body.label_ids)
        if any(
            is_policy_label(label)
            for label in labels(db, include_hidden=True)
            if label.id in changed
        ):
            require_admin(manager)
    before = [label.name for label in current]
    try:
        set_member_labels(db, user, body.label_ids, manager)
    except LabelError as exc:
        raise _fail(exc) from None
    db.flush()
    after = [lb.name for lb in member_labels(db, user.id, include_hidden=True)]
    if before != after:
        activity.record(
            db,
            manager,
            "member.labels_set",
            activity.member_target(user),
            changes={"labels": [before, after]},
        )
    db.commit()
    return [AssignmentOut(**vars(a)) for a in assignments(db).get(user.id, [])]
