//! Reject duplicate names also inside nested, user-defined column maps.
use crate::{Error, Result};
use serde::Deserialize;
use serde::de::{self, DeserializeOwned, MapAccess, SeqAccess, Visitor};
use serde_json::Value;
use std::fmt;

struct Document(Value);

impl<'de> Deserialize<'de> for Document {
    fn deserialize<D: de::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct Reader;
        impl<'de> Visitor<'de> for Reader {
            type Value = Document;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("integer JSON document")
            }
            fn visit_bool<E: de::Error>(self, v: bool) -> std::result::Result<Document, E> {
                Ok(Document(v.into()))
            }
            fn visit_i64<E: de::Error>(self, v: i64) -> std::result::Result<Document, E> {
                Ok(Document(v.into()))
            }
            fn visit_u64<E: de::Error>(self, v: u64) -> std::result::Result<Document, E> {
                Ok(Document(v.into()))
            }
            fn visit_str<E: de::Error>(self, v: &str) -> std::result::Result<Document, E> {
                Ok(Document(v.into()))
            }
            fn visit_unit<E: de::Error>(self) -> std::result::Result<Document, E> {
                Ok(Document(Value::Null))
            }
            fn visit_seq<A: SeqAccess<'de>>(
                self,
                mut seq: A,
            ) -> std::result::Result<Document, A::Error> {
                let mut array = Vec::new();
                while let Some(Document(v)) = seq.next_element()? {
                    array.push(v);
                }
                Ok(Document(Value::Array(array)))
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut map: A,
            ) -> std::result::Result<Document, A::Error> {
                let mut out = serde_json::Map::new();
                while let Some((k, Document(v))) = map.next_entry::<String, Document>()? {
                    if out.insert(k, v).is_some() {
                        return Err(de::Error::custom("duplicate JSON key"));
                    }
                }
                Ok(Document(Value::Object(out)))
            }
        }
        d.deserialize_any(Reader)
    }
}

pub fn parse<T: DeserializeOwned>(text: &str) -> Result<T> {
    let Document(value) = serde_json::from_str(text).map_err(|e| Error::new("invalid_json", e))?;
    serde_json::from_value(value).map_err(|e| Error::new("shape", e))
}
