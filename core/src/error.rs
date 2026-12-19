//! API errors in FastAPI's shape, which the frontend (`errorFrom` in
//! `frontend/src/lib/api.ts`) and the documented contracts rely on:
//!
//! - `{"detail": "message"}` for plain HTTP errors;
//! - `{"detail": {"code": "...", "message": "...", ...}}` for domain errors
//!   with a stable code;
//! - `{"detail": [{"type", "loc", "msg"}, ...]}` with 422 for invalid input.

use axum::http::{HeaderName, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::{json, Map, Value};

pub type ApiResult<T> = Result<T, ApiError>;

#[derive(Debug)]
pub struct ApiError {
    pub status: StatusCode,
    pub detail: Value,
    pub headers: Vec<(HeaderName, HeaderValue)>,
}

impl ApiError {
    pub fn new(status: StatusCode, message: impl Into<String>) -> Self {
        Self { status, detail: Value::String(message.into()), headers: Vec::new() }
    }

    /// A domain error: `detail` is an object with a stable `code` and a human `message`.
    pub fn coded(status: StatusCode, code: &str, message: impl Into<String>) -> Self {
        Self {
            status,
            detail: json!({"code": code, "message": message.into()}),
            headers: Vec::new(),
        }
    }

    /// Add a field next to `code` and `message` (such as `owner` or `supported`).
    pub fn with_field(mut self, key: &str, value: impl Into<Value>) -> Self {
        if let Value::Object(map) = &mut self.detail {
            map.insert(key.to_owned(), value.into());
        }
        self
    }

    pub fn with_header(mut self, name: HeaderName, value: &str) -> Self {
        if let Ok(value) = HeaderValue::from_str(value) {
            self.headers.push((name, value));
        }
        self
    }

    pub fn not_found() -> Self {
        Self::new(StatusCode::NOT_FOUND, "Not Found")
    }

    pub fn unauthorized() -> Self {
        Self::new(StatusCode::UNAUTHORIZED, "Login required.")
    }

    pub fn unauthorized_with(message: impl Into<String>) -> Self {
        Self::new(StatusCode::UNAUTHORIZED, message)
    }

    pub fn forbidden(message: impl Into<String>) -> Self {
        Self::new(StatusCode::FORBIDDEN, message)
    }

    pub fn bad_request(message: impl Into<String>) -> Self {
        Self::new(StatusCode::BAD_REQUEST, message)
    }

    pub fn conflict(message: impl Into<String>) -> Self {
        Self::new(StatusCode::CONFLICT, message)
    }

    /// One invalid field, as pydantic reports it.
    pub fn invalid(loc: &[&str], msg: impl Into<String>) -> Self {
        ValidationErrors::default().field(loc, "value_error", msg).into_error()
    }
}

/// Collects invalid fields of one request body.
#[derive(Debug, Default)]
pub struct ValidationErrors(Vec<Value>);

impl ValidationErrors {
    pub fn field(mut self, loc: &[&str], kind: &str, msg: impl Into<String>) -> Self {
        self.push(loc, kind, msg);
        self
    }

    pub fn push(&mut self, loc: &[&str], kind: &str, msg: impl Into<String>) {
        let mut entry = Map::new();
        entry.insert("type".into(), kind.into());
        entry.insert("loc".into(), loc.iter().map(|s| Value::from(*s)).collect());
        entry.insert("msg".into(), msg.into().into());
        self.0.push(Value::Object(entry));
    }

    /// As `push`, with a location that may hold list indexes.
    pub fn push_at(&mut self, loc: Vec<Value>, kind: &str, msg: impl Into<String>) {
        let mut entry = Map::new();
        entry.insert("type".into(), kind.into());
        entry.insert("loc".into(), Value::Array(loc));
        entry.insert("msg".into(), msg.into().into());
        self.0.push(Value::Object(entry));
    }

    /// As `push`, with the refused value as pydantic reports it (`input`).
    pub fn push_input(&mut self, loc: &[&str], kind: &str, msg: impl Into<String>, input: impl Into<Value>) {
        self.push(loc, kind, msg);
        if let Some(Value::Object(entry)) = self.0.last_mut() {
            entry.insert("input".into(), input.into());
        }
    }

    /// Append another list's entries, in order.
    pub fn extend(&mut self, other: ValidationErrors) {
        self.0.extend(other.0);
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// The entries, as FastAPI would list them.
    pub fn entries(&self) -> &[Value] {
        &self.0
    }

    pub fn into_error(self) -> ApiError {
        ApiError {
            status: StatusCode::UNPROCESSABLE_ENTITY,
            detail: Value::Array(self.0),
            headers: Vec::new(),
        }
    }

    /// Ok when nothing was invalid.
    pub fn finish(self) -> ApiResult<()> {
        if self.is_empty() { Ok(()) } else { Err(self.into_error()) }
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let mut response = (self.status, Json(json!({"detail": self.detail}))).into_response();
        for (name, value) in self.headers {
            response.headers_mut().insert(name, value);
        }
        response
    }
}

impl From<sqlx::Error> for ApiError {
    fn from(err: sqlx::Error) -> Self {
        internal(err)
    }
}

impl From<anyhow::Error> for ApiError {
    fn from(err: anyhow::Error) -> Self {
        internal(err)
    }
}

fn internal(err: impl std::fmt::Display) -> ApiError {
    tracing::error!("internal error: {err}");
    ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, "Internal Server Error")
}
