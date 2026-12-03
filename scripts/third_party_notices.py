"""Print the Python packages installed in Enc0re's image, with their licenses.

Run it inside the image, so the list is exactly what ships (Linux wheels,
extras included, no dev tools), and paste the output into
THIRD_PARTY_NOTICES.md:

    docker run --rm -i --entrypoint python ghcr.io/jesterr0/enc0re:<version> - < scripts/third_party_notices.py

Standard library only.
"""

from importlib.metadata import distributions


def license_of(dist) -> str:
    meta = dist.metadata
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    text = (meta.get("License") or "").strip()
    # Some packages put the whole license text here; keep short names only.
    if text and "\n" not in text and len(text) <= 40:
        return text
    classifiers = [
        c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")
    ]
    return ", ".join(classifiers) or "see its license file"


def main() -> None:
    rows = {}
    for dist in distributions():
        name = dist.metadata["Name"]
        if name and name.lower() not in ("enc0re", "pip"):
            rows[name.lower()] = (name, dist.version, license_of(dist))
    print("| Package | Version | License |")
    print("| --- | --- | --- |")
    for _, (name, version, lic) in sorted(rows.items()):
        print(f"| {name} | {version} | {lic} |")


if __name__ == "__main__":
    main()
