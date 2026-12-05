# Third-party notices

Enc0re itself is MIT-licensed ([LICENSE](LICENSE)). The Docker image `ghcr.io/jesterr0/enc0re` also contains the software below, under its own licenses. All of it is redistributed unmodified.

## Web interface (npm packages bundled into the frontend)

Bundling drops the packages' license files, so the build writes them out again: `third-party-licenses.txt` holds the full license text of every package in the bundle. It is generated on every build by `frontend/third-party-licenses.ts`, ships in the image under `/app/frontend/`, and is served at `/third-party-licenses.txt`.

## Python packages (in `/opt/venv`)

Each package's own license files are installed with it, under `/opt/venv/lib/python3.13/site-packages/<package>-<version>.dist-info/`. Each image build inventories the installed Python distributions and their declared licenses in `/app/python-third-party-notices.md`. This includes transitive dependencies and platform-specific wheels. See the installed license files for the full terms.

**psycopg and psycopg-binary (LGPL-3.0).** Enc0re uses them as separate, unmodified libraries, imported at run time. You may replace them with another build of the same version, or a compatible one, in `/opt/venv` (for example with `uv pip install --python /opt/venv/bin/python` in a derived image, as [docs/extensions.md](docs/extensions.md) shows). Their source is at https://github.com/psycopg/psycopg and on PyPI. `psycopg-binary` includes native libraries (libpq under the PostgreSQL License, OpenSSL, Kerberos, OpenLDAP and others) in `psycopg_binary.libs/`; their notices come with the wheel.

## Other files in the image

- **uv** (`/usr/local/bin/uv`, Astral; MIT or Apache-2.0), copied from `ghcr.io/astral-sh/uv`. Used to install extensions into the image.
- **Base image** `python:3.13-slim` (Debian 13): Python (PSF License) and Debian packages under their own licenses, listed in `/usr/share/doc/*/copyright` inside the image.

## TMDB

Movie and TV metadata and images come from [TMDB](https://www.themoviedb.org/) through TMDB-Service. TMDB's logo (`frontend/src/lib/assets/tmdb-logo.svg`) is used as TMDB's attribution guidelines require, with the notice "This product uses the TMDB API but is not endorsed or certified by TMDB." in every page's footer. Neither the logo nor TMDB's data is covered by Enc0re's license. Each installation's TMDB-Service runs under its operator's own TMDB API key and terms of use.
