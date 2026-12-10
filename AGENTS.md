# TrailblazingTurtle

A Django-based web portal giving HPC users a view of overall cluster usage and their own
usage. Data comes from Prometheus (or compatible: Thanos, VictoriaMetrics, Mimir) for
time-series metrics, plus MySQL databases (the app DB, the Slurm DB) and LDAP. The portal
is modular: each Django app is an optional module that can be enabled/disabled per
deployment. Production example: https://portail.narval.calculquebec.ca/

## Stack

- Python 3.12, Django 5.2, gunicorn
- `djangorestframework` + `djangorestframework-datatables` (REST API, admin-only, token auth)
- `django-ldapdb` (LDAP as a database backend via `database_routers/`)
- `djangosaml2` (SAML2 SSO, the preferred production auth), `mozilla-django-oidc` +
  `PyJWT` (OIDC / OAuth2+JWT), `RemoteUserMiddleware` (Shibboleth-style `REMOTE_USER`)
- `prometheus-api-client` for all metric queries
- `django_csp`, `django-watchman` (health checks), `django-settings-export`,
  `bootstrap_pagination`, crispy forms
- i18n: English and French (`locale/`, `compilemessages`)

## Architecture

- `userportal/` — core project: `settings.py` (loads split settings), `urls.py`,
  `views.py`, `authentication.py` (staff/remote-user backends), `testrunner.py`, `wsgi.py`.
- One directory per portal module, each a self-contained Django app:
  - `jobstats` (main module — per-job performance analysis, `analyze_job.py`),
    `top` (live compute/top nodes), `usersummary`, `accountstats`, `cloudstats`
    (OpenStack), `quotas`, `quotasgpfs`, `nodes`, `cfaccess`, `slurm`, `notes`,
    `ccldap` (LDAP queries), `search`, `pages`.
- `templates/`, `static/`, `locale/` — shared frontend assets; frontend is mostly
  Plotly + DataTables (CDN, see CSP settings).
- `docs/` — MkDocs (material theme) documentation, one page per module plus
  `data.md` (required Prometheus recorder rules/exporters) and `development.md`.
- `kubernetes/`, `podman/`, `Containerfile`, `Containerfile.dev` — deployment artifacts.
- `database_routers/` — routes `ldap` queries to the LDAP backend.

## Settings (important)

Settings are **split files** loaded in alphabetical order from
`userportal/settings/*.py` (see `userportal/settings.py`):

1. `10-base.py` — apps, middleware, auth, REST framework, CSP, languages
2. `11-search.py`, `20-databases.py` (default/slurm/ldap), `21-prometheus.py`
3. `30-cluster.py` — per-cluster config (names, Lustre FS list, login nodes, cost
   model, exporter list, TRES, software regexes)
4. `40-saml.py`, `41-cloudflareaccess.py`, `42-oidc.py`, `43-oauth2jwt.py`
5. `50-logs.py`, `90-tests.py` (test runner + representative user/job/account)
6. `99-local.py` — **local overrides, gitignored** (`userportal/settings/*-local.py`).
   Per-developer values (DB credentials, Prometheus URL/auth, SAML config, cluster
   intro) live here. Never commit this file or the secrets in it
   (`private.key`, `public.cert`, `idp_metadata.xml` are also gitignored).

`example/local.py` is the template for local overrides. `DEMO = True` enables demo
mode with anonymized data.

## Build and run

Local venv: `env/` (gitignored).

```bash
source env/bin/activate

# dev server with a fake logged-in user (see docs/development.md):
REMOTE_USER=someuser@alliancecan.ca affiliation=staff@alliancecan.ca python manage.py runserver

# tests (creates a temp Django DB; reads production Slurm DB + Prometheus read-only —
# needs a representative user/job/account configured in userportal/settings/90-tests.py):
python manage.py test
```

Production container: `Containerfile` (Ubuntu 24.04, python3.12 venv) builds the image;
it applies three runtime patches to installed packages for MariaDB 10.3 support
(`ldapdb.patch`, `dbcheck.patch`, `dbreturning.patch`). `run-django-production.sh`
copies `/secrets/settings/99-local.py` into place and runs gunicorn on :8000
(`$WORKERS`/`$THREADS` env vars). `collectstatic` + `compilemessages` run at build.

## Linting / CI

- Linter: **flake8**. `tox.ini` sets `ignore = E501`

## Conventions

- Modules are optional: add/remove an app in `INSTALLED_APPS` (in `99-local.py` or
  `10-base.py`) and the corresponding URL/menu entry to enable/disable it. Missing
  optional data should hide graphs rather than error.
- Prometheus queries must respect the per-module filter in `PROMETHEUS['filter']`
  (a `default` plus optional per-module overrides).
- New user-facing settings meant for templates should be added to `SETTINGS_EXPORT`.
- Tests are per-app (`<module>/tests.py`) plus `tests/`; the custom
  `userportal/testrunner.py` skips test-DB creation for the externally managed
  `slurm` alias.
- Code style: standard flake8 (long lines ignored up to 200 in CI).
- This repo targets HPC clusters; cluster-specific values (names, costs,
  nodes, software regexes) belong in `30-cluster.py` or `99-local.py`, not hardcoded
  in apps.
