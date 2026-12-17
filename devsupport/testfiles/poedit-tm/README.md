# Poedit translation memory samples

Test data for `virtaal/support/poedittm.py`, which the Migration Assistant
uses to read Poedit's translation memory. Poedit 2 and later keep it as a
Lucene index written by Lucene++ (Lucene 3.0's file format), in
`~/.local/share/poedit/TranslationMemory` on Linux,
`~/Library/Application Support/Poedit/TranslationMemory` on macOS and
`%APPDATA%\Poedit\TranslationMemory` on Windows.

Each sample is a copy of that folder. Next to it, `<sample>.json` lists
every live document as Lucene++'s own `IndexReader` returns it
(`lucene-dump.cpp`): source language, target language, source,
translation and uuid.

## Samples

`poedit-2.3/`: Poedit 2.3 (Ubuntu 20.04's 2.3-1build3, Lucene++
3.0.7-10build5). Saving a file adds all its finished translations.

- `af-saved`: `af.po` opened and saved.
- `af-edited`: then "Remove this entry later" deleted from the file, the
  translation of "Rename the folder" retyped in Poedit, and saved.
- `merged`: then `pt_BR.po` saved 12 times. Each save adds the file
  again as a new segment and deletes the copies it replaces; from the
  tenth segment on they merge.

`poedit-3.4/`: Poedit 3.4.2 (Ubuntu 24.04's 3.4.2-1build3, Lucene++
3.0.9-3.1build1). Saving a file adds nothing: translations typed in
Poedit go in, when another entry is selected, and so do files added with
Preferences > Translation Memory > Manage… > Import Translation Files….

- `af-saved`: `af.po` opened and saved: an empty index.
- `af-imported`: then `af.po` imported.
- `af-edited`: then "Remove this entry later" deleted from the file, the
  translation of "Rename the folder" retyped in Poedit, and saved.
- `merged`: then `pt_BR.po` imported, and twelve translations typed and
  saved one at a time, each save a new segment; the last two as they
  were, which replaces (deletes) the imported copies. From the tenth
  segment on they merge.

`lucene++-3.0.9/`: written by Lucene++ itself (`lucene-variants.cpp`)
with Poedit's fields: every segment as separate files (`noncompound`),
segments sharing one doc store, which Lucene++ writes when a commit outgrows
its memory buffer, as a very large import can (`shared-docstore`,
`shared-docstore-noncompound`), and a sparse `.del` file, which a large
segment with few deletions gets (`sparse-deletions`).
`escaped` holds documents of Poedit before 1.8, with no `v` field and
C-escaped text, beside a later one.

## What Poedit puts into its translation memory

Both versions store the entries of `af.po` alike, except one failing
`msgfmt -c`; they differ in when entries go in.

| Entry in af.po | Stored |
|---|---|
| Translated | yes |
| Untranslated | no |
| Fuzzy, with or without `#\|` previous msgid/msgctxt | no |
| msgctxt | yes, without the context: two entries with the same msgid are two translations of one source |
| Plural, all forms translated | yes, as two entries: msgid with msgstr[0], msgid_plural with msgstr[1] (for a language with two forms) |
| Plural, a form empty | no |
| Fuzzy plural | no |
| Multi-line, tabs | yes, as real newlines and tabs |
| Comments, references, `c-format`, `no-wrap` | yes, without them |
| Non-ASCII, emoji, combining accents | yes, as is |
| msgstr the same as msgid | yes |
| Failing `msgfmt -c` | 2.3: no (Poedit checks the file when it opens it). 3.4: yes when imported (an import doesn't check it) |
| Obsolete (`#~`, `#~\|`) | no |
| Retyped translation | added; the old translation stays |
| Saved or typed again as it was | replaces the old copy |
| Removed from the file | stays |

## Regenerating

`./make-samples.sh` runs everything again in Docker (about six minutes).
`drive-poedit.sh` drives Poedit with xdotool; `lucene-samples.sh` builds
and runs the two Lucene++ programs. A new run gives other timestamps, so
other bytes, but the same documents.
