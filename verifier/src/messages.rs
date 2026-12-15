//! The verifier's JSON messages. Each carries a `message` marker of the form
//! `<message>/v<major>`, and its JSON Schema in `verifier/schemas` is generated
//! from its type here: run `make schemas`, never edit a schema by hand.

use schemars::JsonSchema;
use serde::Serialize;

/// The verifier's version, so that the workflow can refuse a verifier
/// other than the one it was released with.
#[derive(Serialize, JsonSchema)]
pub struct VerifierVersion {
    /// The message marker.
    #[schemars(extend("const" = VerifierVersion::MARKER))]
    message: &'static str,
    /// The verifier's package version.
    version: &'static str,
}

impl VerifierVersion {
    pub const MARKER: &str = "verifier_version/v1";

    pub fn current() -> Self {
        Self {
            message: Self::MARKER,
            version: env!("CARGO_PKG_VERSION"),
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;
    use std::env;
    use std::fs;
    use std::path::Path;

    use schemars::schema_for;

    use super::VerifierVersion;

    /// Regenerates each schema and fails if the committed file differs, or if
    /// a committed file belongs to no message. With `LATTICEVINE_WRITE_SCHEMAS`
    /// set (`make schemas`), it writes the regenerated schemas first.
    #[test]
    fn committed_schemas_match_the_message_types() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("schemas");
        let write = env::var_os("LATTICEVINE_WRITE_SCHEMAS").is_some();
        let mut expected = BTreeSet::new();
        // Every message, each with its marker.
        let messages = [(VerifierVersion::MARKER, schema_for!(VerifierVersion))];
        for (marker, schema) in messages {
            // "verifier_version/v1" is kept as "verifier_version.v1.json".
            let name = format!("{}.json", marker.replace('/', "."));
            let text = serde_json::to_string_pretty(&schema).unwrap() + "\n";
            if write {
                fs::create_dir_all(&dir).unwrap();
                fs::write(dir.join(&name), &text).unwrap();
            }
            let committed = fs::read_to_string(dir.join(&name)).unwrap_or_default();
            assert!(committed == text, "{name} is stale: run `make schemas`");
            expected.insert(name);
        }
        let found: BTreeSet<String> = fs::read_dir(&dir)
            .unwrap()
            .map(|entry| entry.unwrap().file_name().into_string().unwrap())
            .collect();
        assert_eq!(found, expected, "remove each schema no message generates");
    }
}
