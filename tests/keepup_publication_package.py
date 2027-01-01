"""Portable publication contracts for the three adjacent KeepUp repositories."""
from pathlib import Path
import json
import shutil
import subprocess
from urllib.parse import unquote
import re

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPOSITORIES = [ROOT, ROOT.parent / "Keepup-Reminder-Home-Assistant-Integration", ROOT.parent / "Keepup-Reminder-Home-Assistant-Blueprints"]
APP = ROOT / "keepup_reminder"
COMPONENT = REPOSITORIES[1] / "custom_components" / "keepup_reminder"
BLUEPRINTS = REPOSITORIES[2] / "blueprints" / "automation" / "keepup_reminder"


@pytest.mark.parametrize("repository", REPOSITORIES, ids=lambda path: path.name)
def test_each_repository_has_license_identity_and_secret_ignore_rules(repository, tmp_path):
    assert "GNU GENERAL PUBLIC LICENSE" in (repository / "LICENSE").read_text()
    assert "GPL-3.0-or-later" in (repository / "COPYRIGHT").read_text()
    assert "Vasatismart" in (repository / "COPYRIGHT").read_text()
    assert (repository / "README.md").is_file()
    assert (repository / "THIRD_PARTY_NOTICES.md").is_file()
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    shutil.copyfile(repository / ".gitignore", tmp_path / ".gitignore")
    private = ["keepup.env", "app/keepup.env", "keepup.env.backup", ".env.local", "secrets.yaml", "app/data/reminders.db", "app/data/reminders.db-wal", "app/data/reminders.db-shm", "app/data/reminders.db-journal", "app/a.sqlite3-wal", "app/debug.log"]
    source = ["requirements.txt", "config.yaml", "manifest.json", "LICENSE", "services.yaml", "translations/en.json", "keepup.env.example"]
    result = subprocess.run(["git", "-c", "core.excludesfile=/dev/null", "check-ignore", "--no-index", "--stdin"], cwd=tmp_path, input="\n".join(private + source) + "\n", capture_output=True, text=True)
    assert result.returncode in (0, 1), result.stderr
    ignored = set(result.stdout.splitlines())
    assert set(private) <= ignored
    assert not set(source) & ignored


def test_app_descriptor_and_build_context_are_complete_without_lan_exposure():
    repository = yaml.safe_load((ROOT / "repository.yaml").read_text())
    assert repository["name"] == "Vasatismart's Home Assistant Apps"
    assert repository["maintainer"] == "Vasatismart"
    config = yaml.safe_load((APP / "config.yaml").read_text())
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", config["version"])
    assert config["options"]["expose_lan"] is False
    assert config["ports"]["11446/tcp"] is None
    assert config["ingress"] is True
    docker = (APP / "Dockerfile").read_text()
    version_label = re.search(r'io\.hass\.version="([^"]+)"', docker)
    assert version_label and version_label.group(1) == config["version"]
    assert 'org.opencontainers.image.licenses="GPL-3.0-or-later"' in docker
    assert 'CMD ["/run.sh"]' in docker
    for line in docker.splitlines():
        if line.startswith("COPY "):
            for source in line.split()[1:-1]:
                assert (APP / source).exists(), source


def test_installable_component_has_manifest_translations_and_license():
    manifest = json.loads((COMPONENT / "manifest.json").read_text())
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", manifest["version"])
    assert manifest["domain"] == COMPONENT.name == "keepup_reminder"
    assert manifest["codeowners"] == ["@vasatismart"]
    assert manifest["iot_class"] == "local_polling"
    assert manifest["requirements"] == ["python-dateutil==4.0.0"]
    assert "platforms" not in manifest
    assert manifest["issue_tracker"].endswith("Keepup-Reminder-Home-Assistant-Integration/issues")
    assert json.loads((COMPONENT / "strings.json").read_text()) == json.loads((COMPONENT / "translations/en.json").read_text())
    assert (COMPONENT / "LICENSE").read_bytes() == (REPOSITORIES[1] / "LICENSE").read_bytes()
    assert (COMPONENT / "third_party_licenses/python-dateutil/LICENSE").is_file()


def test_all_blueprint_urls_point_to_the_exact_shipped_paths():
    class InputLoader(yaml.SafeLoader):
        pass
    InputLoader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
    paths = sorted(BLUEPRINTS.rglob("*.yaml"))
    assert len(paths) == 10
    assert sum("DEPRECIATED" not in path.parts for path in paths) == 10
    for path in paths:
        document = yaml.load(path.read_text(), Loader=InputLoader)
        relative = path.relative_to(REPOSITORIES[2]).as_posix()
        expected = "https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Blueprints/blob/main/" + relative
        assert document["blueprint"]["source_url"] == expected


def test_blueprint_import_badges_use_canonical_my_home_assistant_links():
    readme = (REPOSITORIES[2] / "README.md").read_text(encoding="utf-8")
    assert "my.home-assistant.com" not in readme
    assert readme.count("https://my.home-assistant.io/badges/blueprint_import.svg") == 10
    links = re.findall(
        r"\]\((https://my\.home-assistant\.io/redirect/blueprint_import/\?blueprint_url=[^)]+)\)",
        readme,
    )
    assert len(links) == 10
    imported = {unquote(link.split("blueprint_url=", 1)[1]) for link in links}
    expected = {
        "https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Blueprints/blob/main/"
        + path.relative_to(REPOSITORIES[2]).as_posix()
        for path in BLUEPRINTS.rglob("*.yaml")
    }
    assert imported == expected


def test_dependency_notice_inventory_points_to_real_verbatim_license_files():
    records = json.loads((APP / "third_party_licenses/manifest.json").read_text())
    assert records
    for record in records:
        assert record["name"] and record["version"] and record["license"]
        assert record["license_files"], record["name"]
        for filename in record["license_files"]:
            assert (APP / filename).is_file(), filename
            assert (APP / filename).stat().st_size > 0


def test_published_readme_relative_links_resolve():
    docs = [repository / "README.md" for repository in REPOSITORIES]
    docs += [REPOSITORIES[2] / "DOCUMENTATION.md"]
    for doc in docs:
        for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", doc.read_text()):
            if "://" in link or link.startswith("#"):
                continue
            target = unquote(link.split("#", 1)[0])
            assert (doc.parent / target).exists(), f"{doc}: {link}"
