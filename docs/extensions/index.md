# Writing and installing extensions

An extension connects Enc0re to the outside world. It is a Python distribution of its own, versioned on its own, that does one or both of:

- **Release source:** reads a tracker and tells Enc0re which releases it saw, over HTTP. Enc0re decides what each sighting means; a matching season pack completes the claim. → [Build a release source](release-source.md)
- **Completion consumer:** reacts when a claim completes (post to a tracker, update a credit sheet) and, if it asks, when one is created, canceled, expired or renewed, and to other events. It runs on its own and asks Enc0re for its events over HTTP, with a token an admin gives it. → [Build a completion consumer](completion-consumer.md)

The [reference adapter](https://github.com/jesterr0/ENC0RE/tree/main/adapters/reference) does both, with the standard library only, and is the worked example throughout. The rules are in the contracts; the tutorials are how to apply them:

| Contract | Version |
| --- | --- |
| [Release source](../reference/contracts/release-source.md) | 1.0 |
| [Completion consumer](../reference/contracts/completion-event.md) | 2.0 |
| [Extension registration](../reference/contracts/extensions.md) (also the compatibility and deprecation policy) | 1.0 |

These are the newest versions. A core keeps accepting the older minor versions of a major; each contract lists what every minor version added.

An extension never imports Enc0re, reads its tables, or shares its database. Enc0re's tables change between versions without notice; the contracts don't.

## Registering

Every extension declares itself with one entry point in the group `enc0re.extensions`. The name is its stable ID; the value is a plain dict in a module that imports nothing heavy:

```toml
# pyproject.toml
[project.entry-points."enc0re.extensions"]
my-tracker = "my_tracker:EXTENSION"
```

```python
# my_tracker/__init__.py
EXTENSION = {
    "contract": "1.0",
    "name": "My Tracker",
    "capabilities": {
        "release_source": {"contract": "1.0"},
    },
    "config": [
        {"name": "MY_TRACKER_API_KEY", "type": "string", "secret": True, "required": True,
         "description": "API key for posting completions."},
    ],
}
```

List every environment variable the extension reads in `config`. `enc0re extensions` shows them (never the values of secret ones) and `enc0re check` refuses to start when a required one is unset. Give them a prefix of your own (`MY_TRACKER_…`) so they can't clash with Enc0re's `ENC0RE_…` variables or another extension's. (The reference adapter ships with Enc0re and uses `ENC0RE_URL`, `ENC0RE_SOURCE_TOKEN` and `ENC0RE_REFERENCE_EVENTS_FILE`; the core never uses those names, and a test checks it.)

A completion consumer (contract 2.0) doesn't register here: an admin adds it under **Releases → Deliveries**, which gives it its token.

The [registration contract](../reference/contracts/extensions.md) has every field, the enabling rules, and the compatibility and deprecation policy.

## Where to go next

| You want to | Page |
| --- | --- |
| Read a tracker and report its releases | [Build a release source](release-source.md) |
| React to completed and changed claims | [Build a completion consumer](completion-consumer.md) |
| Check your extension against the contracts | [Testing](testing.md) |
| Install your extension into an installation | [Deploying](deploying.md) |

## Group-specific web apps

A group can run an IRC dashboard or another custom UI as a separate web service with its own hostname on the same reverse proxy as Enc0re. Enc0re's extension registration covers backend capabilities. The separate app owns its routes, pages and access checks, including sign-in for private pages. If it needs Enc0re data, call the documented APIs from its server using the credentials for that API. [Read API](../reference/contracts/read-api.md) · [Release source API](../reference/contracts/release-source.md)