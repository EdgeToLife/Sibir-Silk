# Технические заметки Sibir Silk

Основа — Sibir Cut 0.3.3 (проверка автора 24.09.2026). Форк Sibir Silk оставляет только перо (0.1.0), добавляет платы из Gerber (0.2.0, командная строка) и режим платы в окне (0.3.0).

## Архитектура

- `models.py` — профиль A1/UMTS, калибровка пера, параметры пера (`PenSettings`), объекты и формат проекта. Проекты Sibir Cut (`material`, калибровка ножа) загружаются: нож отбрасывается.
- `geometry.py` — SVG import (ось Y переворачивается: в SVG она направлена вниз, на столе A1 — от зрителя), affine transforms, simplification and ordering.
- `pipeline.py` — конвейер подготовки траекторий: только контуры, без заливки.
- `gerber.py` — RS-274X: %FS (L/T, A/I), %MO, %AD (C, R, O, P, макросы 1/4/5/20/21/22; 6/7 — внешней окружностью), D01–D03, G01–G03 + G74/G75, регионы G36/G37, %LP (Clear пропускается). Без внешних зависимостей.
- `excellon.py` — сверловка: METRIC/INCH, LZ/TZ, `;FILE_FORMAT=a:b`, `;TYPE=PLATED/NON_PLATED`.
- `shapes.py` — круг, капсула, многоугольник, расстояние до точки, сетка-индекс.
- `board.py` — загрузка архива/папки, определение слоёв (имена EasyEDA/KiCad, расширения, атрибуты X2), вид стороны (низ зеркально по X), реперные отверстия.
- `silk_check.py` — конфликты шелкографии с окнами маски: выборка по оси с шагом 0,05 мм, порог = перо/2 + запас.
- `board_jobs.py` — размещение на столе, метки совмещения (кресты с кольцом или контур, смещённый наружу на половину пера), прокачка, два задания с общей привязкой, выбор линий для дорисовки (по точкам или индексам).
- `board_preview.py`, `board_cli.py` — превью SVG, отчёт, командная строка.
- `sample_board.py`, `board_selftest.py` — искусственная плата и её самотест (входит в `--self-test`).
- `gcode.py` — generator, statistics and second-pass safety validator.
- `pack3mf.py` — packaging and structural inspection of `.gcode.3mf`.
- `board_ui.py` — режим платы в главном окне: загрузка и расчёт в фоновом потоке, отрисовка на столе, перетаскивание (через `Canvas.move` по тегу `board`), выбор линий кликом, правая панель, создание и отправка заданий. Настройки платы — `BoardSettings` в проекте (`project.board`).
- `app.py` — Russian desktop UI; пока открыта плата, события холста и кнопки левой панели передаются в `board_ui.py`.

## Bambu-specific decisions

The verified pause command used by Bambu Studio profiles is `M400 U1`. Starting with 0.2.10 the UMTS job contains no automatic `G28`; the operator must home manually before launching the file with UMTS removed. The file explicitly sends `M104 S0` and `M140 S0`, parks at the accessible front edge, then pauses for installation. Non-zero heating, extrusion and ABL are rejected. A second pause is emitted after returning to the front-edge park so the user can remove UMTS.

The `.gcode.3mf` writer creates the OPC/3MF container, `Metadata/plate_1.gcode`, uppercase MD5, plate metadata, slice metadata, project metadata and thumbnails. The archive is re-opened and checksum-validated by tests.

## Hardware validation boundary

The development environment has no printer. Checked by the user on a Bambu Lab A1 (macOS, December 2026): LAN control (needs LAN Only + Developer Mode), pen calibration, the SVG orientation test, board jobs from the command line with outline registration. Not yet checked on the printer: board mode of the window (0.3.0), `G4` dwell.

A1 Z homing touches the nozzle to the centre of the bed: homing with a board lying there raises Z zero by the board thickness.

## Windows build boundary

The repository contains the Windows CI workflow that builds and self-tests the frozen executable and installer.


## Drawing Z safety

0.2.10 changes drawing Z semantics. PrinterProfile.work_z is treated as calibrated first-contact Z (no spring compression). PenSettings.drawing_press_depth (MaterialProfile in Sibir Cut) derives drawing Z as contact_z - press_depth, while drawing_lift_height derives safe drawing Z as at least contact_z + lift_height. Pressure is hard-limited to 0…0.5 mm and lift must be at least 3 mm. In drawing mode every pen-up move is followed by M400 before XY travel, and every pen-down move is followed by M400 before drawing.


## Direct A1 G-code handoff

0.2.10 changes the hardware handoff path. The executable job is now plain `.gcode`, intended to be copied to microSD and started from the A1 screen. The application no longer uses `.gcode.3mf` as the primary UMTS job because the normal slicer/project workflow can introduce the standard A1 machine-start sequence before the custom path. Orca receives only a geometry-only `*_ORCA_PREVIEW.3mf`. The default UMTS install/remove park is X230 Y10, away from the A1 wipe area.


## In-place UMTS service wait

Bambu firmware controls the parking behavior of `M400 U1`; it may relocate the A1 toolhead to the printer's pause/wiper area. 0.2.10 therefore prohibits `M400 U1` in generated UMTS jobs. The service sequence is now: move to configured park XY, flush moves with `M400`, then hold in place using `M400 S<seconds>`. Old profiles containing `M400 U1` are migrated to the V3 start/end templates.


## G-code additions in Sibir Silk 0.2.0

`generate_gcode` accepts `contact_z` (overrides calibrated first-contact Z, e.g. board surface vs paper), `prime_paths` (drawn first, in order) and `reprime_paths` (one is drawn after every `PenSettings.reprime_every_mm` of drawing). `PenSettings.dwell_ms` adds `G4 P<ms>` after each pen-down; the validator already allowed G4, but its behaviour on A1 firmware is not verified yet, so the default is 0. For SVG jobs with default settings the output is unchanged.
