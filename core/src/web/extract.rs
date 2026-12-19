//! Request helpers: JSON bodies with FastAPI-style 422 errors, the client's
//! address, and running blocking work (Argon2) off the async threads.

use axum::extract::rejection::JsonRejection;
use axum::extract::{FromRequest, FromRequestParts, Request};
use axum::http::request::Parts;
use axum::Json;
use serde::de::DeserializeOwned;

use super::client::client_address;
use super::AppState;
use crate::error::{ApiError, ValidationErrors};

/// A JSON request body. Bad JSON or wrong fields answer 422 with a pydantic-style
/// `detail` list, as FastAPI does.
pub struct Body<T>(pub T);

impl<T, S> FromRequest<S> for Body<T>
where
    T: DeserializeOwned,
    S: Send + Sync,
{
    type Rejection = ApiError;

    async fn from_request(request: Request, state: &S) -> Result<Self, ApiError> {
        match Json::<T>::from_request(request, state).await {
            Ok(Json(value)) => Ok(Body(value)),
            Err(rejection) => Err(body_error(&rejection)),
        }
    }
}

fn body_error(rejection: &JsonRejection) -> ApiError {
    let text = rejection.body_text();
    let mut errors = ValidationErrors::default();
    match rejection {
        JsonRejection::JsonDataError(_) => {
            // serde: "...: missing field `name` at line 1 column 2"
            if let Some(field) = between(&text, "missing field `", "`") {
                errors.push(&["body", field], "missing", "Field required");
            } else if let Some(field) = between(&text, "unknown field `", "`") {
                errors.push(&["body", field], "extra_forbidden", "Extra inputs are not permitted");
            } else {
                let message = text.rsplit_once(": ").map_or(text.as_str(), |(_, m)| m);
                errors.push(&["body"], "value_error", message);
            }
        }
        JsonRejection::JsonSyntaxError(_) => {
            errors.push(&["body"], "json_invalid", "JSON decode error");
        }
        _ => errors.push(&["body"], "missing", "Field required"),
    }
    errors.into_error()
}

fn between<'a>(text: &'a str, start: &str, end: &str) -> Option<&'a str> {
    let rest = &text[text.find(start)? + start.len()..];
    Some(&rest[..rest.find(end)?])
}

/// Path parameters. A value that doesn't parse (`/members/abc`) answers 422,
/// as FastAPI does, not axum's plain-text 400.
pub struct PathParams<T>(pub T);

impl<T, S> FromRequestParts<S> for PathParams<T>
where
    T: DeserializeOwned + Send,
    S: Send + Sync,
{
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, ApiError> {
        match axum::extract::Path::<T>::from_request_parts(parts, state).await {
            Ok(axum::extract::Path(value)) => Ok(PathParams(value)),
            Err(rejection) => {
                // Name the parameter: axum gives its key or its index; a lone
                // value gives neither, then the one that isn't an integer.
                use axum::extract::path::ErrorKind;
                use axum::extract::rejection::PathRejection;
                let raw: Vec<(String, String)> = axum::extract::RawPathParams::from_request_parts(parts, state)
                    .await
                    .map(|raw| raw.iter().map(|(k, v)| (k.to_owned(), v.to_owned())).collect())
                    .unwrap_or_default();
                let key = match &rejection {
                    PathRejection::FailedToDeserializePathParams(e) => match e.kind() {
                        ErrorKind::ParseErrorAtKey { key, .. } | ErrorKind::DeserializeError { key, .. } => {
                            Some(key.clone())
                        }
                        ErrorKind::ParseErrorAtIndex { index, .. } => raw.get(*index).map(|(k, _)| k.clone()),
                        _ => None,
                    },
                    _ => None,
                }
                .or_else(|| raw.iter().find(|(_, v)| v.parse::<i64>().is_err()).map(|(k, _)| k.clone()));
                Err(path_error(key.as_deref()))
            }
        }
    }
}

/// FastAPI's error for a path value that isn't an integer (every typed path
/// parameter of the API is one).
fn path_error(key: Option<&str>) -> ApiError {
    let mut loc = vec!["path"];
    loc.extend(key);
    ValidationErrors::default()
        .field(&loc, "int_parsing", "Input should be a valid integer, unable to parse string as an integer")
        .into_error()
}

/// Query parameters. A missing or malformed one answers 422, as FastAPI does.
pub struct QueryParams<T>(pub T);

impl<T, S> FromRequestParts<S> for QueryParams<T>
where
    T: DeserializeOwned,
    S: Send + Sync,
{
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, ApiError> {
        match axum::extract::Query::<T>::from_request_parts(parts, state).await {
            Ok(axum::extract::Query(value)) => Ok(QueryParams(value)),
            Err(rejection) => {
                let text = rejection.body_text();
                let mut errors = ValidationErrors::default();
                if let Some(field) = between(&text, "missing field `", "`") {
                    errors.push(&["query", field], "missing", "Field required");
                } else {
                    let message = text.rsplit_once(": ").map_or(text.as_str(), |(_, m)| m);
                    errors.push(&["query"], "value_error", message);
                }
                Err(errors.into_error())
            }
        }
    }
}

/// An integer query value, read as pydantic reads one from a string.
pub fn query_int(errors: &mut ValidationErrors, name: &str, raw: Option<&str>) -> Option<i64> {
    let raw = raw?;
    match raw.trim().parse::<i64>() {
        Ok(v) => Some(v),
        Err(_) => {
            errors.push_input(
                &["query", name],
                "int_parsing",
                "Input should be a valid integer, unable to parse string as an integer",
                raw,
            );
            None
        }
    }
}

/// Range check for a query value, as FastAPI's `Query(ge=, le=)` reports it.
pub fn check_range(errors: &mut ValidationErrors, name: &str, value: Option<i64>, min: i64, max: i64) {
    if let Some(v) = value {
        if v < min {
            errors.push(&["query", name], "greater_than_equal", format!("Input should be greater than or equal to {min}"));
        } else if v > max {
            errors.push(&["query", name], "less_than_equal", format!("Input should be less than or equal to {max}"));
        }
    }
}

/// The client's address, corrected for a trusted proxy (`ENC0RE_FORWARDED_ALLOW_IPS`).
pub struct ClientAddr(pub String);

impl FromRequestParts<AppState> for ClientAddr {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        Ok(ClientAddr(client_address(parts, &state.config.forwarded_allow_ips)))
    }
}

/// The request's path as the client sent it (routers are nested under /api).
pub struct FullPath(pub String);

impl<S: Send + Sync> FromRequestParts<S> for FullPath {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self, ApiError> {
        let path = parts
            .extensions
            .get::<axum::extract::OriginalUri>()
            .map(|u| u.path().to_owned())
            .unwrap_or_else(|| parts.uri.path().to_owned());
        Ok(FullPath(path))
    }
}

/// Run CPU-heavy work (password hashing) on the blocking pool.
pub async fn blocking<T, F>(work: F) -> Result<T, ApiError>
where
    F: FnOnce() -> T + Send + 'static,
    T: Send + 'static,
{
    tokio::task::spawn_blocking(work).await.map_err(|err| anyhow::anyhow!(err).into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_quoted_field() {
        assert_eq!(
            between("Failed: missing field `username` at line 1", "missing field `", "`"),
            Some("username")
        );
        assert_eq!(between("nothing here", "missing field `", "`"), None);
    }
}
