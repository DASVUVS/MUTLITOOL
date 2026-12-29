"""Application version, build metadata, and repository constants.

During Windows .exe builds in GitHub Actions, BUILD_COMMIT, BUILD_SHORT_SHA,
and BUILD_DATE are automatically populated with the exact git commit & timestamp.
"""

APP_NAME = "MultiTool"
APP_VERSION = "1.2.0"
BUILD_COMMIT = "dev"
BUILD_SHORT_SHA = "dev"
BUILD_DATE = ""

GITHUB_OWNER = "DASVUVS"
GITHUB_REPO = "MUTLITOOL"
GITHUB_BRANCH = "main"
GITHUB_RELEASE_TAG = "latest"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
