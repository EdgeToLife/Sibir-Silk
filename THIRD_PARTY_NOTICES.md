# Third-party notices

## Sibir Cut
Sibir Silk is a fork of Sibir Cut 0.3.3 by bellyosha: https://github.com/bellyosha/Sibir-Cut
License: GNU GPL-3.0-or-later. The fork keeps the original LAN connection, calibration, G-code generation
and validation code; cutting, raster import, DXF import and hatch fill were removed.

## Bambu Cuts
Reference project: `unrelatedlabs/bambu-cuts`.
License declared by upstream: GNU GPL-3.0-or-later for software; CC BY-NC 4.0 for its 3D model files.
Sibir Cut (and therefore Sibir Silk) does **not** include upstream Bambu Cuts source code or its 3D models. The repository was used as a behavioural/format reference for Bambu cutting workflows and 3MF integration.

## Bambu Studio
Bambu Studio source/configuration was consulted to verify the pause command `M400 U1` and 3MF naming conventions. No Bambu Studio source files are bundled here.

## Python packages
- Shapely — BSD-3-Clause
- Pillow — HPND (icon generation at build time only)
- PyInstaller — GPL-2.0-or-later with bootloader exception
- Eclipse Paho MQTT Python (paho-mqtt) — EPL-2.0 / EDL-1.0
