"""The regions of Canada, the United States and Europe, and where the data for each of them comes from: for "Other regions" on the Downloads
page. All of it is open data. packs.py gets it and brings it into the form the dashboard needs.
A server is asked again with `python3 packs.py check`; what answered last is in ~/.cache/gridsquare/packs-check.json."""
import re


# name: (code, box S W N E, has a sea coast). The code is the state in the address register
STATES = {
    "Alabama": ("AL", (30.1, -88.5, 35.1, -84.8), 1), "Alaska": ("AK", (51.2, -179.2, 71.5, -129.9), 1), "Arizona": ("AZ", (31.3, -114.9, 37.1, -109.0), 0),
    "Arkansas": ("AR", (33.0, -94.7, 36.6, -89.6), 0), "California": ("CA", (32.5, -124.5, 42.1, -114.1), 1), "Colorado": ("CO", (36.9, -109.1, 41.1, -102.0), 0),
    "Connecticut": ("CT", (40.9, -73.8, 42.1, -71.7), 1), "Delaware": ("DE", (38.4, -75.8, 39.9, -75.0), 1), "District of Columbia": ("DC", (38.7, -77.2, 39.0, -76.9), 1),
    "Florida": ("FL", (24.4, -87.7, 31.1, -79.9), 1), "Georgia": ("GA", (30.3, -85.7, 35.1, -80.7), 1), "Hawaii": ("HI", (18.8, -160.4, 22.3, -154.7), 1),
    "Idaho": ("ID", (41.9, -117.3, 49.1, -111.0), 0), "Illinois": ("IL", (36.9, -91.6, 42.6, -87.0), 1), "Indiana": ("IN", (37.7, -88.1, 41.8, -84.7), 1),
    "Iowa": ("IA", (40.3, -96.7, 43.6, -90.1), 0), "Kansas": ("KS", (36.9, -102.1, 40.1, -94.5), 0), "Kentucky": ("KY", (36.4, -89.6, 39.2, -81.9), 0),
    "Louisiana": ("LA", (28.8, -94.1, 33.1, -88.7), 1), "Maine": ("ME", (42.9, -71.1, 47.5, -66.9), 1), "Maryland": ("MD", (37.8, -79.5, 39.8, -75.0), 1),
    "Massachusetts": ("MA", (41.2, -73.6, 42.9, -69.9), 1), "Michigan": ("MI", (41.6, -90.5, 48.3, -82.3), 1), "Minnesota": ("MN", (43.4, -97.3, 49.4, -89.4), 1),
    "Mississippi": ("MS", (30.1, -91.7, 35.1, -88.0), 1), "Missouri": ("MO", (35.9, -95.8, 40.7, -89.0), 0), "Montana": ("MT", (44.3, -116.1, 49.1, -104.0), 0),
    "Nebraska": ("NE", (39.9, -104.1, 43.1, -95.3), 0), "Nevada": ("NV", (35.0, -120.1, 42.1, -114.0), 0), "New Hampshire": ("NH", (42.6, -72.6, 45.4, -70.6), 1),
    "New Jersey": ("NJ", (38.9, -75.6, 41.4, -73.8), 1), "New Mexico": ("NM", (31.3, -109.1, 37.1, -103.0), 0), "New York": ("NY", (40.4, -79.8, 45.1, -71.8), 1),
    "North Carolina": ("NC", (33.8, -84.4, 36.6, -75.4), 1), "North Dakota": ("ND", (45.9, -104.1, 49.1, -96.5), 0), "Ohio": ("OH", (38.4, -84.9, 42.4, -80.5), 1),
    "Oklahoma": ("OK", (33.6, -103.1, 37.1, -94.4), 0), "Oregon": ("OR", (41.9, -124.7, 46.3, -116.4), 1), "Pennsylvania": ("PA", (39.7, -80.6, 42.6, -74.6), 1),
    "Rhode Island": ("RI", (41.1, -71.9, 42.1, -71.1), 1), "South Carolina": ("SC", (32.0, -83.4, 35.3, -78.5), 1), "South Dakota": ("SD", (42.4, -104.1, 46.0, -96.4), 0),
    "Tennessee": ("TN", (34.9, -90.4, 36.7, -81.6), 0), "Texas": ("TX", (25.8, -106.7, 36.6, -93.5), 1), "Utah": ("UT", (36.9, -114.1, 42.1, -109.0), 0),
    "Vermont": ("VT", (42.7, -73.5, 45.1, -71.4), 0), "Virginia": ("VA", (36.5, -83.7, 39.5, -75.2), 1), "Washington": ("WA", (45.5, -124.8, 49.1, -116.9), 1),
    "West Virginia": ("WV", (37.1, -82.7, 40.7, -77.7), 0), "Wisconsin": ("WI", (42.4, -92.9, 47.2, -86.7), 1), "Wyoming": ("WY", (40.9, -111.1, 45.1, -104.0), 0)}

# the provinces: (code, box, has a sea coast or charted lakes)
CANADA = {
    "Alberta": ("AB", (48.9, -120.1, 60.1, -109.9), 0), "British Columbia": ("BC", (48.2, -139.1, 60.1, -114.0), 1), "Manitoba": ("MB", (48.9, -102.1, 60.1, -88.9), 1), "New Brunswick": ("NB", (44.5, -69.1, 48.1, -63.7), 1),
    "Newfoundland and Labrador": ("NL", (46.5, -67.9, 60.5, -52.5), 1), "Northwest Territories": ("NT", (59.9, -136.5, 78.8, -101.9), 1), "Nova Scotia": ("NS", (43.3, -66.5, 47.1, -59.6), 1),
    "Nunavut": ("NU", (51.6, -120.7, 83.2, -61.0), 1), "Ontario": ("ON", (41.6, -95.2, 56.9, -74.3), 1), "Prince Edward Island": ("PE", (45.9, -64.5, 47.1, -61.9), 1), "Quebec": ("QC", (44.9, -79.8, 62.7, -57.0), 1),
    "Saskatchewan": ("SK", (48.9, -110.1, 60.1, -101.3), 0), "Yukon": ("YT", (59.9, -141.1, 69.7, -123.7), 1)}
# Crown land and motor trails of all Canada in two files, made from the provinces' open data (the sources stand in the files): name: (bytes, SHA-256)
LAND = "https://github.com/picocryptfan/dashboard/releases/download/maps-canada-2026-12"
LAND_FILES = {"crown": (17507464, "ca22c5bc1b988413b5215347a50fc43109c1649b2f573ea0da4f03e31f8e30ae"),
              "trails": (2295108, "545c8bde858d190e7c0e41d74a7a19d0fa1b41aabcb08fc011257b3ee04823a8")}
# places of all Canada, made from the open data of the government, OurAirports and OpenStreetMap
SITES = "https://github.com/picocryptfan/dashboard/releases/download/places-canada-2026-12"
SITES_FILES = {"airports": (342876, "666964b95d5416f4c053c66a83ba7397ac59993d609c1f209b391e7e7aa169a9"),
               "harbours": (236984, "fdb3595e12e614797e6592b8fbd5b87a28bdafba2e8cb6453ccf991bf56998fa"),
               "protected": (11587588, "67383ffe41e7ff1be8e783f9f9827aab88c9062e97b912487dec20484cc37cf4")}
RADIO = "https://github.com/picocryptfan/dashboard/releases/download/radio-canada-2026-12"
RADIO_FILES = {"radio": (11906876, "99d611a29ba909c95d10cc111d2b7623f6f2b72631acf50ea318fa465b873941")}
OPEN = {"land": (LAND, LAND_FILES), "sites": (SITES, SITES_FILES), "licences": (RADIO, RADIO_FILES)}            # one download for the whole country each
SHEETS = {"Alberta": 1007, "British Columbia": 1652, "Manitoba": 1168, "New Brunswick": 147, "Newfoundland and Labrador": 1201, "Northwest Territories": 3393, "Nova Scotia": 164, "Nunavut": 9160, "Ontario": 1809,
          "Prince Edward Island": 36, "Quebec": 2824, "Saskatchewan": 874, "Yukon": 1315}               # topographic sheets of 5.1 MB, counted in the government's index on 26 December 2026

COUNTRIES = {
    "Albania": ("AL", (39.6, 19.2, 42.7, 21.1), 1), "Andorra": ("AD", (42.4, 1.4, 42.7, 1.8), 0), "Austria": ("AT", (46.3, 9.5, 49.1, 17.2), 0), "Belarus": ("BY", (51.2, 23.1, 56.2, 32.8), 0),
    "Belgium": ("BE", (49.4, 2.5, 51.6, 6.5), 1), "Bosnia and Herzegovina": ("BA", (42.5, 15.7, 45.3, 19.7), 1), "Bulgaria": ("BG", (41.2, 22.3, 44.3, 28.7), 1), "Croatia": ("HR", (42.3, 13.4, 46.6, 19.5), 1),
    "Cyprus": ("CY", (34.5, 32.2, 35.8, 34.7), 1), "Czechia": ("CZ", (48.5, 12.0, 51.1, 18.9), 0), "Denmark": ("DK", (54.5, 7.9, 57.8, 15.3), 1), "Estonia": ("EE", (57.5, 21.7, 59.8, 28.3), 1),
    "Faroe Islands": ("FO", (61.3, -7.8, 62.5, -6.2), 1), "Finland": ("FI", (59.6, 19.0, 70.2, 31.6), 1), "France": ("FR", (41.3, -5.3, 51.2, 9.7), 1), "Germany": ("DE", (47.2, 5.8, 55.1, 15.1), 1),
    "Greece": ("GR", (34.7, 19.3, 41.8, 29.7), 1), "Hungary": ("HU", (45.7, 16.1, 48.6, 22.9), 0), "Iceland": ("IS", (63.2, -24.7, 66.7, -13.3), 1), "Ireland": ("IE", (51.3, -10.8, 55.5, -5.9), 1),
    "Italy": ("IT", (35.4, 6.6, 47.1, 18.6), 1), "Kosovo": ("XK", (41.8, 20.0, 43.3, 21.8), 0), "Latvia": ("LV", (55.6, 20.8, 58.1, 28.3), 1), "Liechtenstein": ("LI", (47.0, 9.4, 47.3, 9.7), 0),
    "Lithuania": ("LT", (53.8, 20.9, 56.5, 26.9), 1), "Luxembourg": ("LU", (49.4, 5.7, 50.2, 6.6), 0), "Malta": ("MT", (35.7, 14.1, 36.1, 14.6), 1), "Moldova": ("MD", (45.4, 26.6, 48.5, 30.2), 0),
    "Monaco": ("MC", (43.7, 7.4, 43.8, 7.5), 1), "Montenegro": ("ME", (41.8, 18.4, 43.6, 20.4), 1), "Netherlands": ("NL", (50.7, 3.3, 53.6, 7.3), 1), "North Macedonia": ("MK", (40.8, 20.4, 42.4, 23.1), 0),
    "Norway": ("NO", (57.9, 4.4, 71.3, 31.2), 1), "Poland": ("PL", (49.0, 14.1, 54.9, 24.2), 1), "Portugal": ("PT", (36.9, -9.6, 42.2, -6.1), 1), "Romania": ("RO", (43.6, 20.2, 48.3, 29.8), 1),
    "Serbia": ("RS", (42.2, 18.8, 46.2, 23.1), 0), "Slovakia": ("SK", (47.7, 16.8, 49.7, 22.6), 0), "Slovenia": ("SI", (45.4, 13.3, 46.9, 16.7), 1), "Spain": ("ES", (35.9, -9.4, 43.9, 4.4), 1),
    "Sweden": ("SE", (55.2, 10.9, 69.1, 24.2), 1), "Switzerland": ("CH", (45.8, 5.9, 47.9, 10.5), 0), "Turkey": ("TR", (35.8, 25.6, 42.2, 44.9), 1), "Ukraine": ("UA", (44.3, 22.1, 52.4, 40.3), 1),
    "United Kingdom": ("GB", (49.8, -8.7, 60.9, 1.9), 1)}
# countries that publish no open register of their addresses: there the house numbers of the street map are all there is
NO_REGISTER = set("AL AD BG BA BY CY GB GR HU IE MC MD ME MK MT RO SE TR UA XK".split())

USGS = "https://basemap.nationalmap.gov/arcgis/rest/services/{}/MapServer/tile/{{z}}/{{y}}/{{x}}"
# official maps as tiles: (whose, address, deepest zoom, licence)
TOPO = {
    "US": ("USGS, The National Map", USGS.format("USGSTopo"), 15, "Public domain"),
    "AT": ("basemap.at", "https://mapsneu.wien.gv.at/basemap/geolandbasemap/normal/google3857/{z}/{y}/{x}.png", 15, "CC BY 4.0"),
    "BE": ("NGI Belgium, CartoWeb", "https://cartoweb.wmts.ngi.be/1.0.0/topo/default/3857/{z}/{y}/{x}.png", 15, "CC BY 4.0"),
    "CH": ("swisstopo", "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{z}/{x}/{y}.jpeg", 15, "Open, name the source"),
    "CZ": ("CUZK", "https://ags.cuzk.gov.cz/arcgis1/rest/services/ZTM_WM/MapServer/tile/{z}/{y}/{x}", 15, "CC BY 4.0"),
    "DE": ("BKG, TopPlusOpen", "https://sgx.geodatenzentrum.de/wmts_topplus_open/tile/1.0.0/web/default/WEBMERCATOR/{z}/{y}/{x}.png", 15, "DL-DE BY 2.0"),
    "ES": ("IGN Spain, MTN", "https://www.ign.es/wmts/mapa-raster?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=MTN&STYLE=default&FORMAT=image/jpeg&TILEMATRIXSET=GoogleMapsCompatible"
                               "&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}", 15, "CC BY 4.0"),
    "FR": ("IGN France, Plan IGN", "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM"
                                   "&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}", 15, "Licence Ouverte 2.0"),
    "NL": ("PDOK", "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/standaard/EPSG:3857/{z}/{x}/{y}.png", 15, "CC BY 4.0"),
    "NO": ("Kartverket", "https://cache.kartverket.no/v1/wmts/1.0.0/topo/default/webmercator/{z}/{y}/{x}.png", 15, "CC BY 4.0")}
# the same, where the office wants to know who asks: everybody gets a key of their own there, free: (..., the page where it is made)
KEYED = {
    "DK": ("Klimadatastyrelsen, Natur- og Friluftskort", "https://api.dataforsyningen.dk/wms/natur_friluftskort?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=Natur_Friluft_basis,Stednavne"
                                                          "&STYLES=&CRS=EPSG:3857&BBOX={bbox}&WIDTH={w}&HEIGHT={h}&FORMAT=image/png&token={key}", 15, "CC BY 4.0", "https://auth.dataforsyningen.dk/register"),
    "FI": ("National Land Survey of Finland", "https://avoin-karttakuva.maanmittauslaitos.fi/avoin/wmts/1.0.0/maastokartta/default/WGS84_Pseudo-Mercator/{z}/{y}/{x}.png?api-key={key}",
           15, "CC BY 4.0", "https://www.maanmittauslaitos.fi/en/rajapinnat/api-avaimen-ohje")}
NOAA = ("https://gis.charttools.noaa.gov/arcgis/rest/services/MCS/NOAAChartDisplay/MapServer/exts/MaritimeChartService/WMSServer?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap"
        "&LAYERS=0,1,2,3,4,5,6,7,8,9,10,11,12&STYLES=&CRS=EPSG:3857&BBOX={bbox}&WIDTH={w}&HEIGHT={h}&FORMAT=image/png&TRANSPARENT=TRUE")
EMODNET = "https://tiles.emodnet-bathymetry.eu/latest/mean_atlas_land/web_mercator/{z}/{x}/{y}.png"        # x before y, unlike its neighbours
# official nautical charts that are open data: (whose, address, deepest zoom, licence)
CHARTS = {
    "NO": ("Kartverket", "https://cache.kartverket.no/v1/wmts/1.0.0/sjokartraster/default/webmercator/{z}/{y}/{x}.png", 13, "CC BY 4.0. Not for navigation"),
    "FI": ("Traficom", "https://julkinen.traficom.fi/rasteripalvelu/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&STYLE=default&TILEMATRIXSET=WGS84_Pseudo-Mercator"
                       "&TILEMATRIX=WGS84_Pseudo-Mercator:{z}&TILEROW={y}&TILECOL={x}&FORMAT=image/png&LAYER=Traficom:Merikarttasarjat%20public", 13, "CC BY 4.0. Not for navigation")}
# states for which Overture has far fewer addresses than homes (counted on 28 December 2026): the registers of their counties and cities fill the gaps
FILL = set("GA HI ID LA MI MO NH NV NY PA SC SD".split())

# what there is for everybody, and only to look up: (what, for whom, whose, address to ask, note)
MORE = [
    ("Addresses, the register", "CA", "Statistics Canada", "https://www150.statcan.gc.ca/n1/en/catalogue/46260002", "National Address Register, CSV by province"),
    ("Weather warnings", "CA", "Environment Canada", "https://api.weather.gc.ca/collections/weather-alerts", "Used by the Weather page"),
    ("Tides", "CA", "Canadian Hydrographic Service", "https://api-iwls.dfo-mpo.gc.ca/api/v1/stations?time-series-code=wlp-hilo", "Used by the Weather page"),
    ("Street map, search, routes", "", "OpenStreetMap, OSM Scout Server", "https://data.modrana.org/osm_scout_server/countries_provided.json", "Added in OSM Scout Server"),
    ("Street map, raw", "", "Geofabrik", "https://download.geofabrik.de/index-v1-nogeom.json", "OpenStreetMap by country, for other programs"),
    ("Addresses and businesses", "", "Overture Maps", "https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/", "New edition every month"),
    ("Addresses, by source", "", "OpenAddresses", "https://batch.openaddresses.io/api/data?source=us/me/statewide", "Its CSV and GeoJSON files can be added by address"),
    ("Elevation", "", "Terrain Tiles, AWS", "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/8/75/90.png", "The whole world"),
    ("Elevation, 30 m", "", "Copernicus DEM", "https://copernicus-dem-30m.s3.amazonaws.com/?list-type=2&max-keys=1", "The whole world, GeoTIFF"),
    ("Place names", "", "GeoNames", "https://download.geonames.org/export/dump/countryInfo.txt", "CC BY 4.0"),
    ("Airports", "", "OurAirports", "https://davidmegginson.github.io/ourairports-data/airports.csv", "The whole world; those of Canada are under its provinces"),
    ("Buoys and lights", "", "OpenSeaMap", "https://tiles.openseamap.org/seamark/10/540/330.png", "The whole world"),
    ("Satellite picture, 10 m", "", "EOX Sentinel-2 cloudless", "https://tiles.maps.eox.at/wmts/1.0.0/WMTSCapabilities.xml", "The whole world; Layers, Satellite"),
    ("Weather forecast", "", "Open-Meteo", "https://api.open-meteo.com/v1/forecast?latitude=48.8&longitude=2.3&current=temperature_2m", "The whole world"),
    ("Tide gauges", "", "IOC Sea Level Monitoring", "https://www.ioc-sealevelmonitoring.org/service.php?query=stationlist", "Measured levels, the whole world"),
    ("Aerial pictures", "US", "USGS", USGS.format("USGSImageryOnly").format(z=10, y=380, x=310), "Public domain"),
    ("Nautical charts, ENC", "US", "NOAA", "https://www.charts.noaa.gov/ENCs/ENCProdCat.xml", "All charts: 791 MB; by state too"),
    ("River charts, ENC", "US", "US Army Corps of Engineers", "https://ienccloud.us/ienc/products/catalog/IENCU37ProductsCatalog.xml", "Mississippi, Ohio and other rivers"),
    ("Tides", "US", "NOAA CO-OPS", "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/8418150.json", "Predictions for 3,000 stations"),
    ("Weather warnings", "US", "National Weather Service", "https://api.weather.gov/alerts/active/count", "Public domain"),
    ("Weather radio stations", "US", "NOAA Weather Radio", "https://www.weather.gov/nwr/station_listing", "Channels and places"),
    ("Radio licences", "US", "FCC", "https://data.fcc.gov/download/pub/uls/complete/l_amat.zip", "Amateur, land mobile, marine, new every week"),
    ("Official place names", "US", "USGS GNIS", "https://prd-tnm.s3.amazonaws.com/?list-type=2&prefix=StagedProducts/GeographicNames/&max-keys=5", "Public domain"),
    ("Public and protected land", "US", "USGS PAD-US", "https://www.usgs.gov/programs/gap-analysis-project/science/pad-us-data-download", "By state"),
    ("Soundings, measured", "", "Crowdsourced Bathymetry, NOAA and IHO", "https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/?list-type=2&prefix=csb/&max-keys=1", "Echo sounders of ships, the whole world, CSV"),
    ("Sea depths, survey ships", "", "GMRT, Columbia University", "https://www.gmrt.org/services/GridServer/metadata?minlongitude=-63&maxlongitude=-62&minlatitude=47&maxlatitude=48&format=json", "The whole world, 100 m where it was surveyed"),
    ("Sea depths, 450 m", "", "GEBCO", "https://www.gebco.net/data-products/gridded-bathymetry-data", "The whole world"),
    ("Sea depths, 2 to 16 m", "US", "NOAA BlueTopo", "https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com/?list-type=2&prefix=BlueTopo/_BlueTopo_Tile_Scheme/&max-keys=1", "The finest there is; GeoTIFF, very large"),
    ("Weather warnings", "EU", "MeteoAlarm", "https://feeds.meteoalarm.org/feeds/meteoalarm-legacy-atom-france", "One feed for each country"),
    ("Protected nature", "EU", "European Environment Agency", "https://www.eea.europa.eu/en/datahub/datahubitem-view/6fc8ad2d-195d-40f4-bdec-576e7d1268e4", "Natura 2000"),
    ("River charts, ENC", "DE", "ELWIS", "https://www.elwis.de/DE/dynamisch/IENC/", "German waterways"),
    ("Addresses of France", "FR", "Base Adresse Nationale", "https://adresse.data.gouv.fr/data/ban/adresses/latest/csv/adresses-75.csv.gz", "By department; can be added by address"),
    ("Radio licences", "GB", "Ofcom", "https://static.ofcom.org.uk/static/radiolicensing/html/register/WTR.csv", "Wireless Telegraphy Register"),
    ("Roads and postcodes", "GB", "Ordnance Survey, Open Names", "https://api.os.uk/downloads/v1/products/OpenNames/downloads", "Britain publishes no open house numbers"),
    ("Tide gauges", "GB", "Environment Agency", "https://environment.data.gov.uk/flood-monitoring/id/stations?type=TideGauge&_limit=1", "Measured levels")]


# the pages for people to these; the addresses above are only for asking whether the server answers
PAGES = {
    "Canadian Hydrographic Service": "https://tides.gc.ca/", "Environment Canada": "https://weather.gc.ca/", "OpenStreetMap, OSM Scout Server": "https://rinigus.github.io/osmscout-server/",
    "Geofabrik": "https://download.geofabrik.de/", "Overture Maps": "https://overturemaps.org/", "OpenAddresses": "https://openaddresses.io/", "Terrain Tiles, AWS": "https://registry.opendata.aws/terrain-tiles/",
    "Copernicus DEM": "https://registry.opendata.aws/copernicus-dem/", "GeoNames": "https://www.geonames.org/", "OurAirports": "https://ourairports.com/data/", "OpenSeaMap": "https://map.openseamap.org/",
    "EOX Sentinel-2 cloudless": "https://s2maps.eu/", "Open-Meteo": "https://open-meteo.com/", "IOC Sea Level Monitoring": "https://www.ioc-sealevelmonitoring.org/map.php",
    "USGS": USGS.format("USGSImageryOnly"), "NOAA": "https://www.charts.noaa.gov/ENCs/ENCs.shtml", "US Army Corps of Engineers": "https://ienccloud.us/", "National Weather Service": "https://www.weather.gov/",
    "FCC": "https://www.fcc.gov/uls/transactions/daily-weekly", "USGS GNIS": "https://www.usgs.gov/us-board-on-geographic-names/download-gnis-data",
    "Crowdsourced Bathymetry, NOAA and IHO": "https://www.ncei.noaa.gov/maps/iho_dcdb/", "GMRT, Columbia University": "https://www.gmrt.org/", "NOAA BlueTopo": "https://nauticalcharts.noaa.gov/data/bluetopo.html",
    "NOAA CO-OPS": "https://tidesandcurrents.noaa.gov/", "MeteoAlarm": "https://www.meteoalarm.org/", "Ofcom": "https://www.ofcom.org.uk/", "Ordnance Survey, Open Names": "https://osdatahub.os.uk/downloads/open/OpenNames",
    "Environment Agency": "https://environment.data.gov.uk/"}


# where to look further in Europe, country by country: (what, whose, address, note). Pages open in the browser; the address of a map server goes
# into the field for one's own maps. All of them were asked on 28 December 2026
_WMS = "SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap&STYLES=&SRS=EPSG:3857&BBOX={bbox}&WIDTH={w}&HEIGHT={h}&FORMAT=image/png&LAYERS="
LOOK = {
    "AT": [("National map office", "data.gv.at", "https://www.data.gv.at/", "All open data of Austria")],
    "BE": [("National map office", "geo.be", "https://www.geo.be/", "The catalogue of Belgium's maps"), ("Sea charts", "Flemish Hydrography", "https://www.vlaamsehydrografie.be/", "Coast and Scheldt")],
    "BA": [("National map office", "FGU", "https://www.fgu.com.ba/", "Survey of the Federation")],
    "BG": [("National map office", "Cadastre agency", "https://kais.cadastre.bg/", "Cadastre and maps")],
    "HR": [("Topographic map, 1:100,000", "DGU", "https://geoportal.dgu.hr/services/tk/wms?" + _WMS + "TK100", "Map server; ask them for the terms"),
           ("National map office", "DGU Geoportal", "https://geoportal.dgu.hr/", "All official maps"), ("Sea charts", "HHI", "https://www.hhi.hr/en", "The hydrographic office")],
    "CY": [("National map office", "Lands and Surveys", "https://portal.dls.moi.gov.cy/", "Maps and cadastre")],
    "CZ": [("National map office", "CUZK Geoportal", "https://geoportal.cuzk.gov.cz/", "Maps and heights to download")],
    "DK": [("National map office", "Dataforsyningen", "https://dataforsyningen.dk/", "The outdoor map is under Ready to download; the others are at datafordeler.dk"), ("Sea charts", "Geodatastyrelsen", "https://www.gst.dk/", "The hydrographic office")],
    "EE": [("Base map", "Land Board", "https://tiles.maaamet.ee/tm/tms/1.0.0/kaart@GMC/{z}/{x}/{-y}.png", "Map server; name the source"), ("National map office", "Land Board Geoportal", "https://geoportaal.maaamet.ee/eng/", "Maps and heights to download")],
    "FO": [("National map office", "Foroyakort", "https://www.foroyakort.fo/", "Maps of the islands")],
    "FI": [("National map office", "National Land Survey", "https://www.maanmittauslaitos.fi/en/maps-and-spatial-data", "The topographic map is under Ready to download"),
           ("Sea charts", "Traficom", "https://www.traficom.fi/en/access-hydrographic-data-and-licenses", "Free charts and depths")],
    "FR": [("National map office", "IGN", "https://geoservices.ign.fr/", "Maps and heights to download"), ("Sea charts", "SHOM", "https://data.shom.fr/", "To look at online")],
    "DE": [("National map office", "BKG", "https://gdz.bkg.bund.de/", "Open data"), ("Sea charts", "BSH GeoSeaPortal", "https://www.geoseaportal.de/", "Depths and marks")],
    "GR": [("Sea charts", "Hydrographic Service", "https://www.hnhs.gr/en/", "The hydrographic office")],
    "HU": [("National map office", "Geoshop", "https://geoshop.hu/", "Topographic maps, some free")],
    "IS": [("National map office", "Natturufraedistofnun", "https://www.natt.is/en/resources/open-data", "Free maps and heights")],
    "IE": [("National map office", "Tailte Eireann", "https://www.tailte.ie/", "The hydrographic office"), ("Sea floor", "INFOMAR", "https://www.infomar.ie/data", "Survey depths, free")],
    "IT": [("National map office", "Geoportale Nazionale", "https://gn.mase.gov.it/portale/home", "Official maps, 1:25,000 too")],
    "XK": [("National map office", "Kosovo Geoportal", "https://geoportal.rks-gov.net/", "Official maps")],
    "LV": [("National map office", "LGIA", "https://www.lgia.gov.lv/en", "Topographic maps")],
    "LI": [("National map office", "Geodaten", "https://geodaten.llv.li/", "Official maps")],
    "LT": [("National map office", "Geoportal.lt", "https://www.geoportal.lt/geoportal/en/web/en", "Official maps")],
    "LU": [("Open data", "data.public.lu", "https://data.public.lu/en/", "Topographic maps to download")],
    "MD": [("National map office", "Geoportal", "https://geoportal.md/", "Official maps")],
    "NL": [("National map office", "PDOK", "https://www.pdok.nl/", "All open maps"), ("River charts", "Vaarweginformatie", "https://vaarweginformatie.nl/", "Electronic charts, free")],
    "NO": [("National map office", "Geonorge", "https://www.geonorge.no/en/", "Maps and heights to download")],
    "PT": [("National map office", "DGT, SNIG", "https://snig.dgterritorio.gov.pt/", "The catalogue of Portugal's maps"), ("Sea charts", "Instituto Hidrografico", "https://www.hidrografico.pt/", "The hydrographic office")],
    "RO": [("National map office", "ANCPI Geoportal", "https://geoportal.ancpi.ro/", "Being rebuilt")],
    "SI": [("Topographic map, 1:50,000", "GURS", "https://ipi.eprostor.gov.si/wms-si-gurs-dts/wms?" + _WMS + "SI.GURS.DK:DTK50", "Map server; ask them for the terms")],
    "ES": [("National map office", "CNIG", "https://centrodedescargas.cnig.es/CentroDescargas/home", "Every official map to download")],
    "SE": [("National map office", "Lantmateriet", "https://www.lantmateriet.se/en/geodata/our-products/open-data/", "Map files, free, with an account. The free map server ends with 2026"), ("Sea charts", "Sjofartsverket", "https://www.sjofartsverket.se/en/", "The hydrographic office")],
    "TR": [("Sea charts", "SHODB", "https://www.shodb.gov.tr/", "The hydrographic office")],
    "UA": [("Sea charts", "State Hydrography", "https://hydro.gov.ua/", "The hydrographic office")],
    "GB": [("Road map, 1:250,000", "Ordnance Survey", "https://api.os.uk/downloads/v1/products/250kScaleColourRaster/downloads?area=GB&format=TIFF-LZW&redirect", "One file, 134 MB, free"),
           ("National map office", "Ordnance Survey", "https://osdatahub.os.uk/downloads/open", "All its free maps"), ("Sea charts", "Admiralty, UKHO", "https://www.admiralty.co.uk/", "The hydrographic office")]}


def way(url):
    """What an address is: "server" of map tiles, a "file", or a "page" to look at."""
    if "{" in url:
        return "server"
    return "file" if re.search(r"\.(?:zip|gz|mbtiles|gpx|geojson|kml|csv|tiff?)(?:$|\?)|[?&]redirect$", url, re.I) else "page"


def gaps(r):
    """What wasn't found for a region, in words."""
    if r["group"] != "Europe":
        return []
    c = r["country"]
    return [t for t, missing in (("a free official topographic map", c not in TOPO and c not in KEYED), ("an open register of house numbers", c in NO_REGISTER),
                                 ("free official sea charts", r["coast"] and c not in CHARTS)) if missing]


def groups():
    return {"Canada": CANADA, "United States": STATES, "Europe": COUNTRIES}


def region(name):
    """{"name", "code", "country", "group", "box", "coast"} of a region."""
    for group, all_ in groups().items():
        if name in all_:
            code, box, coast = all_[name]
            return {"name": name, "code": code, "country": {"United States": "US", "Canada": "CA"}.get(group, code), "group": group, "box": box, "coast": bool(coast)}
    return None


def more(r):
    """What else there is for a region, to look up."""
    return [(what, r["country"], *rest) for what, *rest in LOOK.get(r["country"], []) if r["group"] == "Europe"] + [m for m in MORE if m[1] in ("", r["country"]) or m[1] == "EU" and r["group"] == "Europe"]
