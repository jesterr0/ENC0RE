# Third-party notices

Enc0re itself is MIT-licensed ([LICENSE](LICENSE)). The Docker image `ghcr.io/jesterr0/enc0re` also contains the software below, under its own licenses. All of it is redistributed unmodified.

## Web interface (npm packages bundled into the frontend)

Bundling drops the packages' license files, so the build writes them out again: `third-party-licenses.txt` holds the full license text of every package in the bundle. It is generated on every build by `frontend/third-party-licenses.ts`, ships in the image under `/app/frontend/`, and is served at `/third-party-licenses.txt`.

As of 0.1.0: `@floating-ui/core`, `@floating-ui/dom`, `@floating-ui/utils`, `@sveltejs/kit`, `bits-ui`, `clsx`, `devalue`, `inline-style-parser`, `runed`, `style-to-object`, `svelte`, `svelte-toolbelt`, `tabbable`, `tailwind-merge`, `tailwind-variants`, `tailwindcss` and `tw-animate-css` (MIT), and `@lucide/svelte` (ISC).

## Python packages (in `/opt/venv`)

Each package's own license files are installed with it, under `/opt/venv/lib/python3.13/site-packages/<package>-<version>.dist-info/`. Generated from the 0.1.0-dev.2 image (the same packages as 0.1.0) with `scripts/third_party_notices.py`; rerun it when dependencies change.

| Package | Version | License |
| --- | --- | --- |
| alembic | 1.20.1 | MIT |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| argon2-cffi-bindings | 26.2.0 | MIT |
| cffi | 2.1.1 | MIT-0 |
| click | 8.5.1 | BSD-3-Clause |
| fastapi | 0.165.0 | MIT |
| h11 | 0.16.0 | MIT |
| httptools | 0.9.0 | MIT |
| idna | 3.20 | BSD-3-Clause |
| Mako | 1.4.3 | MIT |
| markdown-it-py | 4.3.0 | MIT |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| mdurl | 0.1.2 | MIT |
| nh3 | 0.3.8 | MIT |
| opentelemetry-api | 1.45.3 | Apache-2.0 |
| psycopg | 3.3.9 | LGPL-3.0-only |
| psycopg-binary | 3.3.9 | LGPL-3.0-only |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-settings | 2.16.3 | MIT |
| pydantic_core | 2.50.5 | MIT |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| PyYAML | 6.0.4 | MIT |
| SQLAlchemy | 2.1.9 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| tinycss2 | 1.5.1 | BSD License |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.55.0 | BSD-3-Clause |
| uvloop | 0.23.0 | MIT License |
| watchfiles | 1.3.0 | MIT |
| webencodings | 0.6.1 | BSD License |
| websockets | 17.4 | BSD-3-Clause |

**psycopg and psycopg-binary (LGPL-3.0).** Enc0re uses them as separate, unmodified libraries, imported at run time. You may replace them with another build of the same version, or a compatible one, in `/opt/venv` (for example with `uv pip install --python /opt/venv/bin/python` in a derived image, as [docs/extensions.md](docs/extensions.md) shows). Their source is at https://github.com/psycopg/psycopg and on PyPI. `psycopg-binary` includes native libraries (libpq under the PostgreSQL License, OpenSSL, Kerberos, OpenLDAP and others) in `psycopg_binary.libs/`; their notices come with the wheel.

## Other files in the image

- **uv** (`/usr/local/bin/uv`, Astral; MIT or Apache-2.0), copied from `ghcr.io/astral-sh/uv`. Used to install extensions into the image.
- **Base image** `python:3.13-slim` (Debian 13): Python (PSF License) and Debian packages under their own licenses, listed in `/usr/share/doc/*/copyright` inside the image.

## TMDB

Movie and TV metadata and images come from [TMDB](https://www.themoviedb.org/) through TMDB-Service. TMDB's logo (`frontend/src/lib/assets/tmdb-logo.svg`) is used as TMDB's attribution guidelines require, with the notice "This product uses the TMDB API but is not endorsed or certified by TMDB." in every page's footer. Neither the logo nor TMDB's data is covered by Enc0re's license. Each installation's TMDB-Service runs under its operator's own TMDB API key and terms of use.
