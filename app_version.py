"""Single source of truth for the ClipLink application version."""

APP_NAME = "ClipLink"
APP_VERSION = "0.4.18"
# The update channel. By default it reads the project's latest GitHub release,
# so publishing a release (with a ClipLink-Setup.exe asset) is enough to update
# every installed app: the version comes from the tag and the SHA-256 from the
# asset digest GitHub serves. Set CLIPLINK_UPDATE_URL on the installed machine
# to override it, e.g. with a static HTTPS update-manifest.json. The interface
# uses this channel for both checking and installing over the same folder.
UPDATE_MANIFEST_URL = "https://api.github.com/repos/maninhocriativos/cliplink/releases/latest"
