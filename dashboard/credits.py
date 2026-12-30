"""Whose data and programs the dashboard is built on, as shown under Settings, "Sources and licences". Many of them ask to be named.

A licence is given only where its owner states one."""
import regional

OGL = "Open Government Licence - Canada"
_CREDITS = (
    ("Maps", (
        ("Streets, addresses, routes", "OpenStreetMap contributors, through OSM Scout Server", "Open Database License (ODbL)"),
        ("Look of the drawn maps", "Colours after Organic Maps", "Apache License 2.0"),
        ("Businesses", "Overture Maps Foundation, OpenStreetMap contributors", ""),
        ("Coast stations, NAVTEX and marine broadcasts", "Radio Aids to Marine Navigation 2026, Canadian Coast Guard", "Crown copyright; facts from it, not an official version"),
        ("Weather fax stations", "Worldwide Marine Radiofacsimile Broadcast Schedules, National Weather Service", "public domain"),
        ("Diesel and propane", "OpenStreetMap contributors; Alternative Fuels Data Center, US Department of Energy, with Natural Resources Canada (Canada and the United States)", "ODbL; public domain"),
        ("Topographic sheets", "Natural Resources Canada, Toporama", OGL),
        ("Borders of provinces, states and countries", "Natural Earth", "Public domain"),
        ("Crown land", "Ontario, Quebec, Nova Scotia, New Brunswick, Manitoba, Saskatchewan, Alberta, British Columbia, the territories", "Contains information licensed under their Open Government Licences; Quebec: CC BY 4.0"),
        ("Quad and snowmobile trails", "Gouvernement du Québec with FQCQ and FCMQ; Ontario, Manitoba, Alberta, British Columbia, Yukon; OpenStreetMap contributors", "CC BY 4.0, Open Government Licences, ODbL"),
        ("Elevation", "Terrain Tiles on AWS, in Canada from Natural Resources Canada's elevation model", ""),
        ("Satellite, whole world", "EOxCloudless, cloudless.eox.at, by EOX IT Services GmbH (contains modified Copernicus Sentinel data 2025)", "CC BY-NC-SA 4.0, not for commercial use"),
    )),
    ("On the water", (
        ("Nautical charts, shipping lanes, tides", "Canadian Hydrographic Service, Fisheries and Oceans Canada", "Not a replacement for official charts and publications"),
        ("Depths, rocks, wrecks and bridge heights of the United States for boat routes", "NOAA, Office of Coast Survey", "Public domain. Not for navigation"),
        ("Notices to shipping", "Canadian Coast Guard", ""),
        ("Depths away from the charts", "NOAA, ETOPO 2022", "Public domain"),
        ("Harbours, marinas, fishing areas", "Fisheries and Oceans Canada, and the provinces; OpenStreetMap contributors", OGL + "; ODbL"),
        ("Ship positions from the internet", "Open Waters AIS", ""),
    )),
    ("On land and in the air", (
        ("Protected areas, place names, licensed radio stations", "Government of Canada", OGL),
        ("Airports", "OurAirports", "Public domain"),
        ("Aircraft from the internet", "adsb.lol", ""),
        ("Fires seen from space", "NASA FIRMS", ""),
        ("What to do when something goes wrong", "National Weather Service and Ready.gov, United States", "Public domain, word for word"),
        ("Road closures", "511 services of the provinces", ""),
    )),
    ("Weather", (
        ("Forecasts, warnings, marine forecast", "Environment and Climate Change Canada", ""),
        ("Wind, rain, snow and waves on the map", "Open-Meteo.com", ""),
    )),
    ("Radio", (
        ("Signal library", "Signal Identification Wiki, sigidwiki.com, packed by the Artemis project", ""),
        ("Radio control", "Hamlib", ""),
        ("Shortwave predictions", "Method of the International Telecommunication Union, Recommendation P.533", ""),
        ("Space weather", "NOAA Space Weather Prediction Center, hamqsl.com, prop.kc2g.com", ""),
        ("Reception reports", "PSK Reporter", ""),
        ("Satellite orbits", "CelesTrak", ""),
    )),
    ("Lettering, icons, voice", (
        ("Font", "Barlow", "SIL Open Font License"),
        ("Icons", "Material Symbols by Google", "Apache License 2.0"),
        ("Voice", "Piper", ""),
    )),
)
_own = regional.get("CREDITS", {})
CREDITS = tuple((title, (*rows, *_own.get(title, ()))) for title, rows in _CREDITS)
