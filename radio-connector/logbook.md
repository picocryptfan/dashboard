# One full logbook on each computer

Dashboard and OpenPMR's companion app both keep the whole log, and no contact may be there twice. Any other program may join by the same rules. This page is the source for them; `dashboard/tests/logbook-cases.json` (format 2) decides if these words are ever unclear.

Rules of 29 December 2026, agreed by both sides. Dashboard's log works by them (`logbook.py`). The link over which copies meet isn't built yet.

## Entries

A log is a set of **entries**, one per id. An entry is what one device wrote about a contact, as ADIF fields with capital names. Besides the usual ones:

| Field | What it is |
| --- | --- |
| `APP_OPENPMR_UUID` | the id, a UUID in small letters. It never changes |
| `APP_OPENPMR_REV` | the revision: 1, and one more with each version a person writes |
| `APP_OPENPMR_CHANGED` | when this version was written, whole seconds since 1970. Without it: when the contact began |
| `APP_OPENPMR_AKA` | ids of other entries of the same contact, sorted, with spaces between |
| `APP_OPENPMR_GONE` | `Y`: a person deleted the contact. All other fields stay beside it |

1. **An entry is handed on exactly as it came,** field by field, unknown fields too. Entries are never melted together. Only who writes a new version writes the entry anew.
2. **Of two versions of the same id** the one changed later wins; at the same time a contact before a deletion; then the higher revision. If all that is equal: field by field the one that isn't empty, or the larger one, compared as the bytes of the written text and never as a number. `AKA` stands outside of this: it is always the union of both.
3. **Who writes a version** (corrects, deletes, puts back) sets `CHANGED` to now, but at least one second later than every version of that contact they can see. So a wrong clock can't turn round what a person did one after the other. A contact typed anew after a deletion is changed at least as late as that deletion.
4. **A version that loses is kept** by the copy that saw it lose, for itself: not handed on, not in the sums. That goes for the one that was there and for one that arrives and is beaten by a deletion: whoever deleted the contact may never have seen the correction. "Put back" offers the newest version the copy holds.
5. An id is looked up in the whole log, not only in the month that is being compared: a corrected start can move an entry into another month.
6. What a program notes for itself (uploaded, sent on) stays out of the entry. Otherwise two programs outdate each other's versions without a person doing anything.

## What is shown

Which entries are one contact is worked out from the set each time, so the order in which copies meet can't matter.

1. **Together** are entries that are linked by `AKA`, and entries with the same call, band and mode of which each began less than 120 seconds after the one before: a chain. The mode is `SUBMODE`, or `MODE` where there is none; USB and LSB count as SSB. The chain also reaches over the end of a month.
2. **If there is a deletion among them,** only entries changed at that time or later are shown. If there are none, the contact is deleted.
3. **The order** of the rest: corrected ones (revision above 1) first, then the later change, then the smaller id. The first gives its fields, the others fill its gaps. An entry that stands in the `AKA` of one before it and isn't newer fills nothing: the person had seen it. Filled together or not at all: `MODE` with `SUBMODE`, `SIG` with `SIG_INFO`, `MY_SIG` with `MY_SIG_INFO`; and `FREQ` only from an entry with the same band.
4. **The start** is that of the first entry if it was corrected, otherwise the earliest.
5. **The id shown** is the smallest one, `AKA` are all the others.
6. A correction or a deletion of a shown contact is written once: under its smallest id, with all others in `AKA`.

## Comparing two copies

First one line a month (of the start, UTC): the month, the number of entries, and the SHA-256 over the sorted lines `id:rev:sum` with a line feed between them. Then the lines of the months that differ, then the entries themselves.

**The sum of an entry** is the SHA-256 over every field that isn't empty, except the id and the revision: sorted by the bytes of the name, each as `NAME=value` and a line feed, in UTF-8, made from the text as it was handed on.

**A new entry is written in one form,** so that two programs that read the same file make the same entry of it:

- `CALL`, `BAND`, `MODE`, `SUBMODE`, grid squares and `STATION_CALLSIGN` in capitals; no spaces at either end of a value; a line break inside is CR LF
- `QSO_DATE` eight digits, `TIME_ON` six, seconds cut off and not rounded
- `FREQ` in MHz from whole hertz, without zeros at the end or a bare point
- `MODE` and `SUBMODE` as ADIF pairs them (`SSB` with `USB`, `MFSK` with `FT4`); the list is in the cases file

**A contact from a file without an id** gets one made from what it says: UUID version 5, namespace `6f1d5a52-8c1e-4b63-9a43-0a7a1f3f2c11`, text `CALL band MODE seconds` (band in small letters, the submode as the mode, the start in seconds since 1970). The same file read twice, or by both programs, gives the same id.

**In a file for other programs** each shown contact stands once. Deletions are not in it: other programs would take them for contacts.

## A person decides

- More than 20 contacts that would vanish at once: nothing changes until a person on that computer says yes. If they say no, the contacts are written as new versions, later than the deletions, and go back to the other copy.
- A device that is behind says so in one line and catches up by itself. A person is only asked before something that could cost data.

## A limit

If a contact that only one copy has gets its start corrected by more than 120 seconds, and another device's own record of it arrives afterwards, two contacts are shown. Nothing is lost; the person deletes one.

## Agreed, not built

- **When.** A contact goes to every linked device when it is made. Each connection starts with a comparison.
- **Who makes a contact.** What the radio sent by itself (FT8, FT4) is logged once, by the program at the radio's end; the others get it from there. What is typed is made where it is typed.
- **The copy that lives with the radio.** A stick in the radio's own USB socket holds the whole log too. The radio only stores and hands out; the programs merge.
- **The link.** A message type of its own, with a switch of its own at home for each paired device, off at first. Bounded sizes, only known fields, nothing that names a file. A security review of its own before it is switched on anywhere.
