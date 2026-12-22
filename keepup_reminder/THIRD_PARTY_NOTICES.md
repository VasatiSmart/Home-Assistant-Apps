# Third-party notices — KeepUp backend

KeepUp's original code is GPL-3.0-or-later. This does not replace separately installed dependencies' licenses. Verbatim upstream license and notice files are preserved under `third_party_licenses/`.

This inventory records the backend-only Python 3.11 environment tested during release preparation. The runtime requirements are not locked; actual installed versions and transitive dependencies can differ. Re-inventory a built image before distributing it. This is a Python-package notice inventory, not a complete container/OS SBOM or legal clearance of every binary combination.

| Distribution | Tested version | Declared license | Relationship |
|---|---|---|---|
| annotated-doc | 0.0.7 | MIT | transitive |
| annotated-types | 0.8.0 | MIT | transitive |
| anyio | 4.16.0 | MIT | transitive |
| certifi | 2026.11.20 | MPL-2.0 | transitive |
| charset-normalizer | 3.5.3 | MIT | transitive |
| click | 8.5.1 | BSD-3-Clause | transitive |
| dateparser | 1.5.1 | BSD-3-Clause | direct |
| fastapi | 0.168.4 | MIT | direct |
| h11 | 0.16.0 | MIT | transitive |
| idna | 3.22 | BSD-3-Clause | transitive |
| opentelemetry-api | 1.46.2 | Apache-2.0 | transitive |
| psutil | 7.2.2 | BSD-3-Clause | direct |
| pydantic | 2.14.4 | MIT | direct |
| pydantic_core | 2.50.5 | MIT | transitive |
| python-dateutil | 4.0.0 | BSD-3-Clause | direct |
| pytz | 2026.6 | MIT | direct |
| regex | 2026.12.19 | Apache-2.0 AND CNRI-Python | transitive |
| requests | 2.34.2 | Apache-2.0 | direct |
| SQLAlchemy | 2.1.10 | MIT | direct |
| starlette | 1.11.2 | BSD-3-Clause | transitive |
| typing-inspection | 0.4.5 | MIT | transitive |
| typing_extensions | 4.16.0 | PSF-2.0 | transitive |
| tzdata | 2026.6 | Apache-2.0 | transitive |
| tzlocal | 5.4.5 | MIT | direct |
| urllib3 | 2.8.1 | MIT | transitive |
| uvicorn | 0.58.0 | BSD-3-Clause | direct |

Upstream copyright and license notices are retained, not reassigned to Vasatismart. `regex` declares `Apache-2.0 AND CNRI-Python`; its upstream notice identifies inherited CPython/re-module code. `certifi` declares MPL-2.0. These are not relabeled as GPL-only; any redistribution must respect their applicable terms. Home Assistant and Python/Debian container components retain their own terms. Source-only repository preparation is not a certification that a future externally redistributed container has met all corresponding-source obligations. No third-party runtime dependency code is vendored here; these files are license notices only.
