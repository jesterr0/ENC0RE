"""Write inbox notices in the transaction that produced them."""

from sqlalchemy.orm import Session

from enc0re.models import InboxNotice


def send_notice(db: Session, recipient_id: int, *, kind: str, title: str, message: str) -> None:
    db.add(InboxNotice(recipient_id=recipient_id, kind=kind, title=title, message=message))
