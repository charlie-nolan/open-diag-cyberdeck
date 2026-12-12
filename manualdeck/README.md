# Manual viewer (manualdeck)

Read-only viewer for the knowledge DBs. No LLM, nothing is written to `kb/`.

Works with: the [Home app](../app/README.md) (same car lists, VIN decoding and picture cache), the
[Office app](../bizdeck/README.md) (read the full page behind a Diagnose step) and [Quick Ask](../quickask/README.md) for
a one-line question. The databases come from [kb/README.md](../kb/README.md); decisions in
[ADR-0016](../docs/adr/0016-office-apps.md).

    cd ~/open-diag-cyberdeck && venv/bin/python -m manualdeck          # window
    venv/bin/python -m manualdeck --install-icon                      # add "Manual Viewer" to the app menu (never autostart)
    venv/bin/python -m manualdeck --vin <VIN> | --make Toyota --model Camry --year 2004

- Car: VIN (decoded with app/vehicle_id.py) or Make / Model / Year / Engine lists, like the Home app. LAST CAR is a
  button, never automatic. Search works with only the make picked; CONTENTS needs model + year.
- CONTENTS: the car's FSM and CHARM pages as a tree, with a path filter. Pages show their figures inline ([fig]),
  labor/parts rows, codes and referenced pages as links. PREV/NEXT PAGE turn pages within the car.
- SEARCH scopes: manual pages (kb_retriever keyword + code/identifier search, no embedder), trouble code, torque
  specs, labor & parts, bulletins/NHTSA/forum fixes, owner threads (comm_* + the original text from
  kb/<make>.threads.db when present), baked DTC cards (kb/cards_<make>.db and the make DB's dtc_card).
- Pictures: FSM figures from kb/images/<doc>/<stem>.webp (deck) or test_batch_out/<manual>/ (PC). CHARM pictures from
  the CHARM images LMDB when `CHARM_LMDB` points at it, else tools/charm_pic_server.py (app config pic_url,
  then 127.0.0.1:8765), cached in cache/charm/ (same cache as the Home app). Only real picture bytes
  are cached.
- Keys: Ctrl+L VIN, Ctrl+M make, F2 contents, F3/Ctrl+F search, Ctrl+1..7 scope, Alt+Left/Right back/forward,
  Ctrl+PgDn/PgUp next/prev page, Ctrl+= / Ctrl+- text size, F6 list <-> page, Tab/Enter follow links, Ctrl+Q quit.
- The deck gets it from tools/deck_pull.sh. Tests: `venv/bin/python -m unittest discover -s manualdeck/tests -t .`
- Known DB quirk shown as-is: CHARM pages shared by several cars keep the first car's path (e.g. 72 Tahoe 2003
  labor pages start with "T10 Blazer ..."), and some GM DTC descriptions start with ", " (the viewer trims it).
