# Localzet icon theme

`index.theme` declares one scalable application context for the approved
Localzet brand mark and symbol. The package builder generates a three-profile
Localzet icon theme family: Blue resolves folders through Yaru-blue, Purple
through Yaru-purple, and Black through Yaru-purple-dark. Standard artwork stays
upstream and is not copied or redrawn here.

Folders, GNOME actions, categories, devices, MIME types, places, emblems,
status icons, and application icons stay sourced from the installed upstream
themes.

Refresh the installed icon theme family with:

```sh
python3 scripts/generate-icon-theme.py
```
