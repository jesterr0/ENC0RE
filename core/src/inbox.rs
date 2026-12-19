//! Notices in a member's inbox (the Python core's `enc0re.inbox`).

use sqlx::PgConnection;

pub async fn send_notice(
    db: &mut PgConnection,
    recipient_id: i64,
    kind: &str,
    title: &str,
    message: &str,
) -> sqlx::Result<()> {
    sqlx::query("INSERT INTO inbox_notice (recipient_id, kind, title, message) VALUES ($1, $2, $3, $4)")
        .bind(recipient_id)
        .bind(kind)
        .bind(title)
        .bind(message)
        .execute(db)
        .await?;
    Ok(())
}
