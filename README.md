# Dashboard

One full-screen program for a tablet or laptop in a truck, on a boat or on foot: maps and directions, weather, marine charts, tides,
radio, books. Made for touch, and made to work **without internet**.

![Directions, with the speed limit and what comes next](pictures/drive.webp)

- **Maps:** streets, topographic, nautical, satellite, with elevation, trails, businesses and house numbers. Directions by voice.
- **On the water:** charts, depths, routes around land, anchor alarm, ships (AIS), tides, marine forecast.
- **Weather:** forecast, warnings and radar for where you are, or for any place you choose when there is no GPS.
- **Coast radio:** NAVTEX messages and weather fax charts straight from the air, with the stations and times of the Canadian Coast Guard. Needs a
  shortwave receiver, or a connected radio that passes on its sound. So far tried with made-up signals only.
- **Library:** Wikipedia and hundreds of other books from Kiwix in every language, and your own maps and documents. A car stuck in snow, water on the road, lightning on the water: what to do, word for word from official pages, by a tap or a question.
- **Radio, if you have one:** receivers from RTL-SDR to HackRF and Malachite, APRS, frequencies, shortwave predictions, satellite passes with the
  frequency following the Doppler shift.
- **Logbook** that can be merged with other full copies: nothing twice, and what was deleted can be put back. Reads and writes ADIF.
- **Mesh radios:** Meshtastic and MeshCore, both at the same time, by USB, Wi-Fi or Bluetooth.
- **Any other radio:** a small program of its own can bring it to the Radio page, which then shows what that radio can do. This is new and has
  only been tried with a made-up radio, not with a real one that sends. If you allow it, that radio leaves its frequency at set times,
  fetches the marine forecast or NAVTEX, and comes back; it tells you before, and you can cancel.
- **Scheduled frequencies:** one list of what is on the air at set times: forecasts, NAVTEX, APRS, ships and more. Dashboard recommends the radio
  for each by what its antenna is made for, writes down what it hears, and moves the weather map with it when there is no internet.
- **Trip:** GPS quality, tracks, dashcam, stops along the way: gas, diesel, propane to refill or exchange, food, places to sleep. Diesel and propane
  are marked in Canada and, as far as OpenStreetMap knows them, in the United States.
- **A phone as the backup GPS** over Wi-Fi, for when the device's own receiver has nothing.

## Pictures

| | |
| --- | --- |
| [![Rain on the map, hour by hour](pictures/rain.webp)](pictures/rain.webp)<br>Rain on the map, hour by hour | [![The outdoors map, with contours and trails](pictures/outdoors.webp)](pictures/outdoors.webp)<br>The outdoors map, with contours and trails |
| [![Directions at night](pictures/night.webp)](pictures/night.webp)<br>Directions at night | [![The next 24 hours and the week](pictures/forecast.webp)](pictures/forecast.webp)<br>The next 24 hours and the week |
| [![What is this signal? It says how sure it is](pictures/identify.webp)](pictures/identify.webp)<br>What is this signal? It says how sure it is | [![Books that work without internet](pictures/books.webp)](pictures/books.webp)<br>Books that work without internet |

**[All pages in pictures](PICTURES.md)**

Every place, station and contact in the pictures is an example. Maps © OpenStreetMap contributors; forecasts by Environment and Climate Change Canada and
Open-Meteo; tides by the Canadian Hydrographic Service.

## Install

    ./install.sh

The script says which packages are missing and offers to install them (Arch, Debian and Ubuntu, Fedora). Nothing outside your home folder
is changed without asking. It needs GTK 4 with libadwaita 1.7 or newer: Debian 13, Ubuntu 25.04, Fedora 42, a current Arch, or anything newer; and 4 GB of memory.

It is made for a screen on its side, 1280 by 800 points or more. Held upright it works from 800 points of width; that is new, and tried on a made-up screen only.

It was made on an Arch-based Linux with KDE Plasma and Wayland, and is used every day there. On Debian 13, Ubuntu 26.04 and Fedora 44 it was installed fresh, started,
and its tests were run; not yet on a real device with one of these, with its GPS, sound and radios. TabKeys needs a desktop that lets a keyboard lie over other
windows: KDE Plasma, Sway and Hyprland do, GNOME doesn't.

On GNOME (tried with GNOME Shell 50, without a real screen) Dashboard works with GNOME's own touch keyboard, and the anchor alarm wakes the screen. Long trip mode dims
the screen there but doesn't switch it off, because a touch wouldn't wake it again.

## The first start

**Set up** opens by itself and leads through four steps:

1. **Where.** Provinces of Canada, states of the United States, countries of Europe; one or several.
2. **Maps.** Say how much space you want to give. It ticks what fits, the most useful first; you can change every line.
3. **GPS and camera.** It finds what is built in or plugged in, tries the speeds, and shows whether it works. Both are optional.
4. **What else.** Books in your language, companion programs, your town for the weather.

**What there is.** For Canada and the United States everything: streets, house numbers, businesses, topographic maps, nautical charts, depths, elevation.
For Canada also Crown land and the trails for quads and snowmobiles, airports, harbours, marinas and boat launches, parks and protected areas, and the licensed radio
stations: small files for all provinces at once, as far as there is open data. Licences of private persons are in it without the name.
For Europe it depends on the country. Each region has a page that says what can be downloaded, what wasn't found, and where to look for it.
The topographic maps of Finland and Denmark are free, but their offices want you to get a key of your own; there is a place for it.
**Your own maps** come in there too, from a file or from an address: MBTiles, GeoTIFF, KAP, GPX, KML, GeoJSON, CSV with addresses, ZIP, or a map server.

You find it again under System, Downloads, Set up. Something missing for your region? The key **Something missing?** on those pages
opens a request here with the details filled in.

**Something doesn't work?** System, Settings, Version, **Report a problem**. It opens a report here that you read and send yourself. If you leave the switch on,
technical details go along: the version, the system, and where in the program it failed. No position, no names of your files, no call sign; you can read it all first.

## Updating

System, Settings, Version shows whether there is a newer one, installs it when you tap, and can go back to the one before. Your maps, places and settings
stay. It looks once a day while there is internet; that can be switched off there.

## How the three work together

| Project | Alone | Together |
| --- | --- | --- |
| **Dashboard** | everything above | |
| **TabKeys**, touch keyboard | in every program | comes with the dashboard; its keyboard key opens it |
| **Talk**, push to talk | speaks with Claude Code or a program of yours | orders like "zoom in" or "find me gas" go to the dashboard, answers are read aloud |

None needs the others. Install them in any order; they find each other.

## What it uses from others

Street maps, search and directions come from [OSM Scout Server](https://rinigus.github.io/osmscout-server/), books from
[Kiwix](https://kiwix.org). Library, Add, Programs installs these and more. The sources of all data are listed under System, Settings.

A transceiver is reached through [Hamlib](https://hamlib.github.io). Under Radio, Radios, Connect a radio, "Radio through Hamlib" starts Hamlib by itself, without a
port that others could reach. It was tried with Hamlib's made-up radio only, never with a real one, so it starts with "Only listen" switched on: then it can't send.
Leave that on until frequency, mode and signal are right. Then switch it off, connect a dummy load or your antenna, and press Hold to talk once, briefly, while you
watch the radio. It is made by the project [OpenPMR](https://github.com/picocryptfan/openpmr).

The older way still works, for sharing the radio with other programs: start `rigctld` for your radio, and the dashboard finds it at port 4532. That port is open to
every program on the device, and probably to web pages too: whoever reaches it can make the radio transmit. So start it only while you need it, never at every boot,
and set the radio's own transmit timer. If the radio's cable was out, end `rigctld` and start it again (`pkill -KILL rigctld`): with some radios it otherwise
runs at full load and never finds back (seen with Hamlib 4.7.2 and an FT-817).

## Honest limits

- Charts and depths here are **not for navigation** in the legal sense. Carry official ones.
- Closed roads come by themselves for Quebec and British Columbia; the other provinces give out a free key. Weather warnings: Canada, United States, Europe.
- The radio functions are young; not every device was tried. A phone as GPS, the coast radio, the Malachite, radios through Hamlib,
  mesh radios over Bluetooth and the maps that need a key haven't been tried with real ones yet.

## For developers

Python and GTK 4, no build step. `gridsquare.py` starts everything, `page_*.py` are the pages, `cm_*.py` the layout, `packs.py` and
`regions.py` the downloads. `tests/run_all.sh` runs everything on an invisible screen; some tests need downloaded maps.

## Licence

Copyright (C) 2026 picocryptfan. Free software under the GNU General Public License, version 3 or (at your option) any later version:
use it, change it and pass it on; who passes it on, changed or not, passes on the source under the same terms. There is no warranty. The whole
text is in `LICENSE`. Parts by others keep their own licences, see `THIRD-PARTY.md`.
