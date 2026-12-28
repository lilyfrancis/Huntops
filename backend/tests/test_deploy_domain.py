"""The domain in a share preview must be the domain we serve.

Vite writes og:url and og:image into index.html at build time, so the value
has to reach the image build as a build argument. It did not, so every
production build baked in a hardcoded host — and kept baking it in after
the site moved, pointing every WhatsApp and Facebook preview at a domain
that now serves a parking page.

These read the deployment files because the frontend has no test runner,
and a silent mismatch here is invisible until someone shares a link.
"""

import pathlib

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.prod.yml"
DOCKERFILE = ROOT / "frontend" / "Dockerfile.prod"
VITE_CONFIG = ROOT / "frontend" / "vite.config.ts"


def _web_service() -> dict:
    return yaml.safe_load(COMPOSE.read_text())["services"]["web"]


def test_the_site_url_is_derived_from_the_served_domain():
    """Set separately, the two drift. Derived, they cannot."""
    args = _web_service()["build"]["args"]

    assert args["VITE_SITE_URL"] == "https://${DOMAIN}"


def test_the_build_argument_actually_reaches_vite():
    """An arg declared in compose and not in the Dockerfile is dropped
    without an error, which is how this went unnoticed."""
    dockerfile = DOCKERFILE.read_text()

    for name in _web_service()["build"]["args"]:
        assert f"ARG {name}" in dockerfile, name
        assert f"ENV {name}=${name}" in dockerfile, name
        assert dockerfile.index(f"ENV {name}") < dockerfile.index("npm run build"), name


def test_no_deployment_file_still_names_the_old_host():
    """The site is jobquick.site. A stale default is worse than none: it
    looks deliberate and resolves to someone else's page."""
    for path in (COMPOSE, DOCKERFILE, VITE_CONFIG):
        assert "huntops.site" not in path.read_text(), path.name
