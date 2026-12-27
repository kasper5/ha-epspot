#!/bin/sh
# Upgrade only the EPspot custom component. No HA restart or API calls.
set -eu
umask 077
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
config=${1:-/config}
dest="$config/custom_components/epspot"
src="$here/custom_components/epspot"
[ -f "$config/configuration.yaml" ] && [ -f "$dest/manifest.json" ] && [ ! -L "$dest" ] ||
  { echo "Hittar ingen vanlig EPspot-installation. Ingen ändring gjord." >&2; exit 1; }
grep -Eq '"version"[[:space:]]*:[[:space:]]*"0\.2\.1"' "$dest/manifest.json" &&
grep -Eq '"domain"[[:space:]]*:[[:space:]]*"epspot"' "$dest/manifest.json" ||
  { echo "Uppgraderingen kräver EPspot 0.2.1. Ingen ändring gjord." >&2; exit 1; }
for file in __init__.py api.py model.py ledger.py sensor.py binary_sensor.py coordinator.py controls.py manifest.json services.yaml config_flow.py const.py strings.json translations/en.json; do
  [ -s "$src/$file" ] || { echo "Ofullständigt arkiv." >&2; exit 1; }
done
mkdir -p "$config/epspot-backups"
staging=$(mktemp -d "$config/epspot-backups/v021-XXXXXXXX")
cp -R "$src" "$staging/new"
chmod -R u+rwX,go+rX "$staging/new"
echo "Tidigare version sparas i $staging/epspot"
mv "$dest" "$staging/epspot"
if ! mv "$staging/new" "$dest"; then
  mv "$staging/epspot" "$dest"
  exit 1
fi
echo "EPspot 0.4.0 installerad. Kör ha core check och starta om Home Assistant vid godkänd kontroll."
