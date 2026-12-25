# Vasatismart's Home Assistant Apps

Home Assistant apps maintained by **Vasatismart**. This shared repository currently contains **KeepUp Reminders** in `keepup_reminder/`.

## Install KeepUp

[![Add Vasatismart's Home Assistant Apps repository](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fvasatismart%2FHome-Assistant-Apps)

The button opens Home Assistant’s add-repository dialog. It requires Supervisor and this repository to be published on GitHub; adding the repository does not automatically install an app.

1. On a Home Assistant installation with Supervisor, open **Settings → Apps → App store → ⋮ → Repositories** (older interfaces call these Add-ons).
2. Add `https://github.com/vasatismart/Home-Assistant-Apps` and refresh the store.
3. Install **KeepUp Reminders**, configure the timezone, and start it.
4. Open its web UI through **Home Assistant Ingress**. Keep `expose_lan: false` and leave port `11446/tcp` unmapped.

This is a custom repository, not a claim of a default-store listing. Direct LAN API access, if explicitly enabled and mapped, has **no authentication** and can change/delete reminder data. Never forward it to the internet.

- [App documentation](keepup_reminder/DOCS.md)
- [Technical reference](keepup_reminder/technical%20DOCUMENTATION.md)
- Integration: `https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Integration`
- Blueprints: `https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Blueprints`

Install the integration and blueprints separately; adding this app repository does not install either of them.

## Development and tests

The complete KeepUp suite lives in `tests/`. Check out the integration and blueprint repositories as siblings of this repository, using their exact names above. From this repository root:

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r tests/requirements.txt
env -u PYTHONPATH -u PYTHONHOME PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider
```

Tests target Home Assistant 2026.12.3 and pytest 9.2.0. They sandbox import-time databases; no personal database is required. Offline tests do not prove installation or delivery on a live Home Assistant instance. The app backend also runs with Python 3.11; see its native-development instructions.

## License

Original KeepUp/repository material: **GNU GPL v3 or later**, copyright **Vasatismart**. See [LICENSE](LICENSE), [COPYRIGHT](COPYRIGHT), and [third-party notices](THIRD_PARTY_NOTICES.md). Other apps added in future may carry component-specific licenses.
