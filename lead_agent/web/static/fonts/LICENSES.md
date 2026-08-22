# Local font provenance and licenses

Assets were reviewed and prepared on 2026-08-21. No font is loaded from a CDN.
The subset outputs below were generated with `fonttools 4.63.0` and Brotli
WOFF2 support.

## MiSans display fallback (not redistributed)

- Intended role: headings and brand display text.
- Official source: <https://hyperos.mi.com/font/en/download/>
- Official license: `MiSans Fonts Intellectual Property License Agreement`,
  linked by Xiaomi from that page.
- Upstream version/commit: the official download page does not publish a
  release number or source-control commit, so none is claimed here.
- Source file: none downloaded into this project.
- Subset command: not applicable.
- Decision: MiSans is **not redistributed**. Xiaomi's agreement says the font
  may not be adapted or redeveloped and may not be further distributed. Both
  local subsetting and shipping `display.woff2` would conflict with those
  terms. The display stack therefore remains `MiSans`, `PingFang SC`,
  `Hiragino Sans GB`, and system sans-serif; a locally installed MiSans may be
  used by the browser, otherwise the documented fallback is used.

## Noto Sans SC body subset

- Local file: `body.woff2`
- Official repository: <https://github.com/google/fonts>
- Pinned commit: `008f47aa68a60f07e4f6adc926ab78e19a88d92f`
- Source file: `ofl/notosanssc/NotoSansSC[wght].ttf`
- Source version: `Version 2.004-H2;hotconv 1.0.118;makeotfexe 2.5.65603`
- Source SHA-256: `a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da`
- Output SHA-256: `800e6f562456ab1e44abca1c0aca6aa8532e62662584d2c38a445331fd7d9804`
- License: SIL Open Font License 1.1. The exact pinned license is retained as
  `OFL-NotoSansSC.txt`.
- Subset: static interface text from all Jinja templates plus Basic Latin and
  Latin-1. Dynamic company names may fall through to the documented system
  Chinese font fallback.

```sh
find lead_agent/web/templates -type f -name '*.html' \
  -exec sed -E 's/<[^>]*>/ /g' {} + > /tmp/lead-agent-interface-text.txt
python -m fontTools.subset 'NotoSansSC[wght].ttf' \
  --output-file=lead_agent/web/static/fonts/body.woff2 \
  --flavor=woff2 --text-file=/tmp/lead-agent-interface-text.txt \
  --unicodes=U+0020-007E,U+00A0-00FF --layout-features='*' --no-hinting \
  --name-IDs='*' --name-legacy --name-languages='*'
```

## IBM Plex Mono utility subset

- Local file: `mono.woff2`
- Official repository: <https://github.com/IBM/plex>
- Pinned commit: `bf260093582f04622aacc1e9f9ca604d7ccd0c42`
- Source file: `packages/plex-mono/fonts/complete/ttf/IBMPlexMono-Regular.ttf`
- Source version: `Version 2.005`
- Source SHA-256: `7c6fbddca4b700be918f5f6183d9bd4464fa427fe435f0b480d77fe2bb8c5a43`
- Output SHA-256: `3ade7addf7605beb70cbaee7516a761dc78377ae1efe3ab444cc00451b3bc849`
- License: SIL Open Font License 1.1. The exact pinned license is retained as
  `OFL-IBMPlexMono.txt`.
- Reserved-name handling: IBM reserves the name `Plex`. Before subsetting, the
  modified copy's family, full, unique, typographic-family, and PostScript
  names were changed to `Lead Mono Subset` / `LeadMonoSubset-Regular`; the
  shipped font does not use the reserved family name.
- Subset: the same static interface text plus Basic Latin and Latin-1.

```sh
cp IBMPlexMono-Regular.ttf IBMPlexMono-Lead-Regular.ttf
python -c 'from fontTools.ttLib import TTFont; import sys; p=sys.argv[1]; f=TTFont(p); n=f["name"]; n.names=[x for x in n.names if x.nameID not in (1,3,4,6,16)]; [(n.setName(value, name_id, platform, encoding, language)) for name_id,value in ((1,"Lead Mono Subset"),(3,"Lead Mono Subset Regular 2026"),(4,"Lead Mono Subset Regular"),(6,"LeadMonoSubset-Regular"),(16,"Lead Mono Subset")) for platform,encoding,language in ((3,1,0x409),(1,0,0))]; f.save(p)' IBMPlexMono-Lead-Regular.ttf
python -m fontTools.subset IBMPlexMono-Lead-Regular.ttf \
  --output-file=lead_agent/web/static/fonts/mono.woff2 \
  --flavor=woff2 --text-file=/tmp/lead-agent-interface-text.txt \
  --unicodes=U+0020-007E,U+00A0-00FF --layout-features='*' --no-hinting \
  --name-IDs='*' --name-legacy --name-languages='*'
```
