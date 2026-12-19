//! Named parameters (`:name`) for the large hand-written queries ported from the
//! Python core, turned into PostgreSQL's positional `$n` for sqlx.
//!
//! Only names present in the parameter list are replaced, and `::` casts are
//! left alone, so `NULL::int` and `'x'::regdictionary` survive.

use sqlx::postgres::PgArguments;
use sqlx::query::Query;
use sqlx::{Arguments, Postgres};

#[derive(Clone, Debug)]
pub enum Param {
    I32(i32),
    I64(i64),
    Bool(bool),
    Text(String),
    TextArray(Vec<String>),
}

/// A query built from SQL with `:name` placeholders and its named values.
pub struct Named {
    pub sql: String,
    args: Vec<Param>,
}

impl Named {
    pub fn new(sql: &str, params: &[(&str, Param)]) -> Self {
        let mut out = String::with_capacity(sql.len());
        let mut order: Vec<&str> = Vec::new();
        let bytes = sql.as_bytes();
        let mut i = 0;
        while i < bytes.len() {
            let c = bytes[i];
            let is_cast = i + 1 < bytes.len() && bytes[i + 1] == b':' || i > 0 && bytes[i - 1] == b':';
            if c == b':' && !is_cast {
                let start = i + 1;
                let mut end = start;
                while end < bytes.len() && (bytes[end].is_ascii_alphanumeric() || bytes[end] == b'_') {
                    end += 1;
                }
                let name = &sql[start..end];
                if let Some((known, _)) = params.iter().find(|(n, _)| *n == name) {
                    let index = match order.iter().position(|n| n == known) {
                        Some(p) => p + 1,
                        None => {
                            order.push(known);
                            order.len()
                        }
                    };
                    out.push_str(&format!("${index}"));
                    i = end;
                    continue;
                }
            }
            out.push(c as char);
            i += 1;
        }
        let args = order
            .iter()
            .map(|name| params.iter().find(|(n, _)| n == name).expect("listed").1.clone())
            .collect();
        Self { sql: out, args }
    }

    pub fn arguments(&self) -> PgArguments {
        let mut args = PgArguments::default();
        for p in &self.args {
            let added = match p {
                Param::I32(v) => args.add(*v),
                Param::I64(v) => args.add(*v),
                Param::Bool(v) => args.add(*v),
                Param::Text(v) => args.add(v.clone()),
                Param::TextArray(v) => args.add(v.clone()),
            };
            added.expect("encode query argument");
        }
        args
    }

    pub fn query(&self) -> Query<'_, Postgres, PgArguments> {
        sqlx::query_with(&self.sql, self.arguments())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replaces_names_and_keeps_casts() {
        let q = Named::new(
            "SELECT NULL::int, 'a'::regdictionary FROM t WHERE x = :mt AND y = :id AND z = :mt AND :unknown",
            &[("mt", Param::Text("tv".into())), ("id", Param::I64(5))],
        );
        assert_eq!(q.sql, "SELECT NULL::int, 'a'::regdictionary FROM t WHERE x = $1 AND y = $2 AND z = $1 AND :unknown");
        assert_eq!(q.args.len(), 2);
    }
}
