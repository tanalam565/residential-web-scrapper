"""
urls.py — All scraper URL lists and property display names.

Edit this file to add, remove, or rename properties without touching scraper logic.

Sections:
  ENGRAIN_URLS  / ENGRAIN_NAMES  — used by scraper_engrain.py (Engrain/SightMap properties)
  NORMAL_URLS   / NORMAL_NAMES   — used by scraper_normal.py  (all other property types)
"""

from urllib.parse import urlparse


# ══════════════════════════════════════════════════════════════════════════════
# ENGRAIN / SIGHTMAP PROPERTIES  (scraper_engrain.py)
# ══════════════════════════════════════════════════════════════════════════════

ENGRAIN_URLS = [
    "https://callowayatlascolinas.com/floorplans/",
    "https://rent.brookfieldproperties.com/floorplans/?nab=1&propertyId[]=1807793",
    "https://www.rainymeadows.com/floorplans/#location",
    # casaazultownhomes.com replatformed under new management (Arbor
    # Properties, Webflow + AppFolio) — the old /floorplans/#location URL now
    # 404s. No SightMap on the new site; /availability is where listings
    # render. Engrain's table/text-block fallbacks may pick units up, but this
    # needs a verification pass — if the AppFolio embed stays unreadable,
    # this property should move to NORMAL_URLS with a supported model or be
    # flagged for manual handling.
    "https://www.casaazultownhomes.com/availability",
    "https://meravintagepark.com/floorplans/",
    "https://www.ivypointcypress.com/floorplans/#location",
    "https://www.discoveryatwestroad.com/floorplans/#location",
    "https://soleacopperfield.com/floorplans/",
    "https://www.camdenliving.com/apartments/leander-tx/camden-leander/available-apartments",
    "https://www.thepattenwest.com/floor-plans",
    "https://berkshirecreekside.com/floorplans/",
    "https://monarchexchangespring.com/floorplans/",
    "https://www.windsorcommunities.com/properties/legacy-at-windsor/floorplans/?spaces_tab=map",
    "https://www.heritageatlakeside.com/plano/heritage-at-lakeside/conventional/",
    "https://www.agorastoneoak.com/Floor-plans.aspx",
    "https://www.irtliving.com/Apartments-In/San-Antonio-TX/Los-Robles",
    "https://www.steeplewaydowns.com/houston/steepleway-downs/conventional/",
    "https://www.discoveryatmandolin.com/interactive-map",
    "https://sightmap.com/embed/x1p8dmddvd6",
    "https://www.liveatthegriffin.com/interactive-leasing",
    "https://www.raveneauxapts.com/houston/raveneaux/conventional/",
    "https://www.irtliving.com/Apartments-In/Tampa-FL/Vantage-On-Hillsborough",
    "https://www.helixatmedcenter.com/houston/helix-at-med-center/conventional/",
    "https://www.olympusatwatersideestates.com/floor-plans",
    "https://www.vecinaapts.com/san-antonio/vecina-mt/conventional/",
    "https://sawmillvillageapts.com/floorplans/",
    "https://www.akelius-properties.us/leander-park/floorplans",
    # willowickapt.com rebuilt on RentCafe/Yardi (rebranded "The Wick", Jul
    # 2026) and its /floorplans page now embeds a SightMap
    # (sightmap.com/embed/m9pz8q24pk1) — verified live with 28 units listed.
    # It previously sat in NORMAL_URLS where Models 4/5 found 0 units because
    # the old DOM they targeted no longer exists. Engrain's sightmap-iframe
    # strategy is the right tool now.
    "https://www.willowickapt.com/floorplans",
    "https://www.liveatgreenhouseapartments.com/houston-tx-apartments/greenhouse/conventional/",
    "https://harlowspringcypress.com/floorplans/",
    "https://villasatlegacy-plano.com/floorplans/",
    "https://amiraatwestly.com/floorplans/",
    "https://districtatmemorial.com/floorplans/",
    "https://lakeshorevillas-apts.com/floorplans/",
    "https://www.pinesofwoodforest.com/houston/pines-of-woodforest/conventional/",
    "https://www.audubonvillagetampa.com/floorplans/#location",
    "https://somersetapthomes.com/floorplans/",
    "https://www.springsapartments.com/apartments/tx/rosenberg/springs-at-summer-park/floor-plans",
    "https://www.brazosranch-apts.com/rosenberg/brazos-ranch/conventional/",
    "https://broadstonetoscano.com/floorplans/?arbitrary_1=1",
    "https://elanmedcenter.com/floorplans/",
    "https://www.mezzomedcenter.com/Floor-plans.aspx?oll_ilm=obl&oll_utm_source=gmb&oll_utm_medium=organic",
    "https://adenineapartments.com/floorplans/",
    # avenuesatcypress.com moved to NORMAL_URLS 2026-08-18 — the site is an
    # Entrata platform property (unit_crawler Model 5/7 territory); in the
    # engrain list it fell through to text parsing and produced junk rows.
    "https://cortland.com/apartments/cortland-north-haven/available-apartments/",
    "https://cortland.com/apartments/cortland-waters-edge/available-apartments/",
    "https://www.thearborsofeulessapartments.com/apartments/tx/euless/floor-plans#/",
    "https://www.devonnorthgate.com/irving/devon-on-northgate/conventional/",
    "https://www.broadstoneonmedical.com/floorplans?utm_source=gmb&utm_medium=organic&oll_rccustomid=Mzg0NDk%3D-Bt0i93uucs0%3D&oll_utm_source=gmb&oll_utm_medium=organic",
    "https://www.mallardcreekkingwood.com/floorplans/#location",
    "https://www.towncentercrossingapts.com/kingwood/town-center-crossing/conventional/?oll_switch_cls%5Bid%5D=64893&switch_cls%5Bid%5D=64893&oll_utm_source=gmb&oll_utm_medium=organic",
    "https://signatureridgeliving.com/floorplans/",
    "https://thejaxapts.com/floorplans/",
    "https://www.prestonpeakapartments.com/floorplans?utm_source=gmb&utm_medium=organic&oll_utm_source=gmb&oll_utm_medium=organic",
    "https://www.morgan-properties.com/apartments/oh/fairfield/cobblestone-grove/check-availability#/",
    "https://www.udr.com/dallas-apartments/addison/addison-apartments-at-the-park/apartments-pricing/interactive/#/?layers=0,1&beds=1,2,3,0",
    "https://www.olympusauburnlakes.com/floor-plans",
    "https://www.encoreonthebay.com/floorplans/#location",
    "https://www.liveatshoronclearlake.com/floorplans/#availabilities/",
    "https://www.liveatvillasbythebay.com/floorplans/#availabilities/",
    "https://www.udr.com/dallas-apartments/farmers-branch/the-canal/apartments-pricing/interactive/#/?layers=0,1&beds=1,2",
    "https://www.falltreeapts.com/floorplans/",
    "https://1368483.onlineleasing.realpage.com/#k=95236",
    "https://www.irtliving.com/Apartments-In/Cypress-TX/Carrington-Park-at-Huffmeister?switch_cls%5Bid%5D=101750&utm_source=google&utm_medium=organic&utm_campaign=carringtonparkathuffmeister&utm_content=gmb-listing",
    "https://tuscanlakesapt.com/floorplans/",
    "https://cortland.com/apartments/cortland-fossil-creek/available-apartments/",
    "https://www.villasatcypresswood.net/houston/villas-at-cypresswood/conventional/",
    "https://www.oaksproperties.com/apartments/tx/las-colinas/hackberry-creek/floor-plans#/floorplans/1990823257/",
    "https://palmerlascolinas.com/floorplans/",
    "https://verandaatcenterfield.com/floorplans/",
    "https://www.trailwoodvillageliving.com/kingwood/trailwood-village-apartments/conventional/",
    "https://parkatstoneoak.com/Floor-plans.aspx",
    "https://www.durringtonridge.com/floorplans",
    "https://www.blairatbitters.com/floorplans/#location",
    "https://liveellecollection.com/floorplans/",
    "https://villagesofcypresscreek.com/floorplans/",
    "https://www.lakesat610.com/floorplans/#location",
    "https://www.thecreoleonyorktown.com/houston/creole-on-yorktown/conventional/",
    "https://www.pearlcitycentre.com/houston/pearl-citycentre-north/conventional/",
    "https://www.oakwoodvillageorange.com/floorplans/#location",
    "http://theaddisonapthomes.com/floorplans/#availabilities/",
    "https://www.theayvaapts.com/floorplans/#location",
    "https://oaksatgreenviewapts.com/floorplans/",
    "https://www.archerstonecanyon.com/Floor-plans.aspx",
]

ENGRAIN_NAMES = {
    "rent.brookfieldproperties.com": "The Arbors of Las Colinas",
    "callowayatlascolinas.com": "Calloway at Las Colinas",
    "casaazultownhomes.com": "casaazul Townhomes",
    "willowickapt.com": "The Wick",
    "rainymeadows.com": "Rainy meadows",
    "meravintagepark.com": "Mera Vintage Park",
    "discoveryatwestroad.com": "Discovery AT WEST ROAD",
    "ivypointcypress.com": "IVY POINT Cypress",
    "missionhill-apartments.com": "MISSION HILL APARTMENTS",
    "camdenliving.com": "CAMDEN, LEANDER",
    "thepattenwest.com": "THE PATTEN WEST",
    "soleacopperfield.com": "SOLEA COPPERFIELD",
    "monarchexchangespring.com": "MONARCH EXCHANGE",
    "berkshirecreekside.com": "BERKSHIRE CREEKSIDE",
    "heritageatlakeside.com": "HERITAGE AT LAKESIDE",
    "agorastoneoak.com": "AGORA STONE OAK",
    "steeplewaydowns.com": "STEEPLEWAY DOWNS APARTMENT",
    "windsorcommunities.com": "WINDSOR",
    "discoveryatmandolin.com": "DISCOVERY AT MANDOLIN",
    "liveatthegriffin.com": "THE GRIFFIN",
    "irtliving.com/Apartments-In/San-Antonio-TX/Los-Robles": "LOS ROBLES",
    "irtliving.com/Apartments-In/Tampa-FL/Vantage": "VANTAGE ON HILLSBOROUGH",
    "irtliving.com/Apartments-In/Cypress-TX/Carrington": "CARRINGTON PARK AT HUFFMEISTER",
    "raveneauxapts.com": "Raveneaux Apartments",
    "helixatmedcenter.com": "HELIX AT MED CENTER",
    "senderoridge.com": "SENDERO RIDGE",
    "vecinaapts.com": "VECINA",
    "sawmillvillageapts.com": "SAW MILL VILLAGE",
    "gardensatgreenhouse.com": "THE GARDENS AT GREENHOUSE",
    "liveatgreenhouseapartments.com": "GREENHOUSE APARTMENTS",
    "harlowspringcypress.com": "HARLOW SPRING CYPRESS",
    "olympusproperty.com/apartments/tx/richmond": "OLYMPUS AT WATERSIDE ESTATES",
    "olympusproperty.com/apartments/tx/spring": "OLYMPUS AUBURN LAKES",
    "amiraatwestly.com": "AMIRA AT WESTLY",
    "districtatmemorial.com": "DISTRICT AT MEMORIAL",
    "akelius-properties.us": "LEANDER PARK",
    "pinesofwoodforest.com": "PINES OF WOODFOREST",
    "audubonvillagetampa.com": "AUDUBON VILLAGE, TAMPA",
    "somersetapthomes.com": "SOMERSET APARTMENT HOMES",
    "springsapartments.com": "SPRINGS AT SUMMER PARK",
    "villasatlegacy-plano.com": "VILLAS AT LEGACY",
    "lakeshorevillas-apts.com": "LAKESHORE VILLAS",
    "broadstonetoscano.com": "BROADSTONE TOSCANO",
    "elanmedcenter.com": "ELAN MED CENTER",
    "adenineapartments.com": "ADENINE APARTMENT HOMES",
    "brazosranch-apts.com": "BRAZOS RANCH APARTMENT HOMES",
    "thearborsofeulessapartments.com": "THE ARBORS",
    "devonnorthgate.com": "DEVON NORTHGATE",
    "mezzomedcenter.com": "MEZZO KIRBY MED CENTER",
    "broadstoneonmedical.com": "BROADSTONE ON MEDICAL",
    "mallardcreekkingwood.com": "MALLARD CREEK",
    "cortland.com/apartments/cortland-north-haven": "CORTLAND NORTH HAVEN",
    "cortland.com/apartments/cortland-fossil-creek": "CORTLAND FOSSIL CREEK",
    "cortland.com/apartments/cortland-waters-edge": "CORTLAND WATERS EDGE",
    "signatureridgeliving.com": "SIGNATURE RIDGE",
    "thejaxapts.com": "THE JAX",
    "morgan-properties.com": "COBBLESTONE GROVE",
    "towncentercrossingapts.com": "TOWN CENTER CROSSING",
    "encoreonthebay.com": "ENCORE ON THE BAY",
    "udr.com/dallas-apartments/addison": "ADDISON APARTMENTS AT THE PARK",
    "udr.com/dallas-apartments/farmers-branch": "THE CANAL",
    "prestonpeakapartments.com": "PRESTON PEAK",
    "liveatshoronclearlake.com": "SHOR ON CLEAR LAKE",
    "falltreeapts.com": "FALL TREE APARTMENTS",
    "liveatvillasbythebay.com": "VILLAS BY THE BAY",
    "villasatcypresswood.net": "VILLAS AT CYPRESSWOOD",
    "tuscanlakesapt.com": "GRAND VILLAS AT TUSCAN LAKES",
    "onetownecrestapts.com": "ONE TOWNECREST APARTMENTS",
    "oaksproperties.com": "OAKS HACKBERRY CREEK",
    "myaltamonte.com": "ALTAMONTE",
    "theayvaapts.com": "THE AYVA",
}


# ══════════════════════════════════════════════════════════════════════════════
# NORMAL LAYOUT PROPERTIES  (scraper_normal.py)
# ══════════════════════════════════════════════════════════════════════════════

NORMAL_URLS = [
    # Entrata platform — moved from ENGRAIN_URLS 2026-08-18 (auto-detects M5/M7)
    "https://www.avenuesatcypress.com/cypress/avenues-at-cypress/conventional/",
    # Model 3 — SPA hash-routing (#/)
    "https://www.harperatthepark.com/apartments/tx/san-antonio/floor-plans#/",
    "https://www.sterlingplaceapartments.com/apartments/oh/columbus/floor-plans#/",
    "https://www.thevillasatwestroad.com/apartments/tx/houston/floor-plans#/",
    "https://www.sunblossomwoods.com/apartments/tx/houston/floor-plans#/",
    "https://www.liveatlyndon.com/apartments/tx/houston/floor-plans#/",
    "https://www.liveatgracewoods.com/apartments/tx/austin/floor-plans#/",
    "https://www.costabellaapts.com/apartments/tx/san-antonio/floor-plans#/",
    "https://www.hilltopatshavano.com/apartments/tx/san-antonio/floor-plans#/",
    "https://www.resortatjeffersonridge.com/apartments/tx/irving/floor-plans#/",
    "https://www.ranchomirageirvingtx.com/apartments/tx/irving/floor-plans#/",
    "https://www.resortatjeffersonpark.com/apartments/tx/irving/floor-plans#/",
    "https://www.ashmoreapartments.com/apartments/tx/pasadena/floor-plans#/",
    "https://www.rayfordsedgeapartments.com/apartments/tx/spring/floor-plans#/",
    "https://www.govillagesofwildwood.com/apartments/oh/fairfield/floor-plans#/",
    "https://www.abbeyresidential.com/apartments/tx/spring/spring-town-center/floor-plans#/",
    "https://www.teakwoodatseabrook.com/apartments/tx/seabrook/floor-plans#/",
    "https://www.abbeyresidential.com/apartments/tx/houston/willow-place/floor-plans#/",
    "https://www.estatesatcypress.com/apartments/tx/cypress/floor-plans#/",
    "https://www.liveatoakgrove.com/apartments/tx/houston/floor-plans#/",
    "https://www.thelincapartments.com/apartments/tx/houston/floor-plans#/",
    "https://www.windfernmeadows.com/apartments/tx/houston/floor-plans#/",
    "https://www.treehouse-austin.com/apartments/tx/austin/floor-plans#/",
    "https://www.abbeyresidential.com/apartments/tx/houston/grant-road/floor-plans#/", 
    "https://www.thefreddapts.com/apartments/tx/san-antonio/floor-plans#/",
    # Model 4 — /floorplans cards → detail page with apt cards (auto-detected)
    "https://www.islandclubapts.com/floorplans/",
    "https://www.monarchatmedicalcenter.com/floorplans",
    "https://www.benttreeportarthur.com/floorplans",
    "https://www.stationatelmcreek.com/floorplans",
    "https://www.kelleroaksapartments.com/floorplans/",
    "https://www.logansmillliving.com/floorplans",
    "https://www.elandiswaters.com/floorplans",
    "https://www.countrysquareapts.net/floorplans",
    "https://www.hermosavillageapartments.com/floorplans",
    "https://www.stassneysoco.com/floorplans",
    "https://www.chelseaatfallbrook.com/floorplans",
    "https://www.belvedereatspringwoods.com/floorplans",
    "https://www.liveedgeandstone.com/floorplans",
    "https://www.mysouthwestvillage.com/floorplans",
    "https://www.bellavistaonpark.com/floorplans",
    "https://www.legendssanantonio.com/floorplans",
    "https://www.harborcovetx.com/floorplans",
    "https://www.thestandardatlegacy.com/floorplans",
    "https://www.bellespringbranch.com/floorplans",
    "https://www.terracecoveliving.com/floorplans",
    "https://www.thevillasatrogersranch.com/floorplans",
    "https://www.talltimbers-apts.com/floorplans",
    "https://www.pearceatpavilion.com/floorplans",
    "https://www.providenceatchampions.com/floorplans",
    "https://legacy.anterra.com/floorplans",
    "https://www.waterfordatsummerpark.com/floorplans?utm_knock=g",
    "https://www.heatherridge.net/floorplans",
    "https://www.stonecanyonapts.com/floorplans",
    "https://www.valricostationapartments.com/floorplans",
    "https://www.ardenwoodsapt.com/floorplans/",
    "https://www.windingcreekapts.com/floorplans/#floorplans",
    "https://www.liveatwoodridge.com/floorplans",
    "https://www.mercercrossing.net/floorplans",
    "https://www.townecentrevillage411.com/floorplans",
    "https://www.avenuesattl.com/floorplans",
    "https://www.carmelcreekside.com/floorplans",
    "https://www.lakeforestapartment.com/floorplans",
    "https://www.fairfieldpointeapartments.com/floorplans",
    "https://www.avalonatchaseoaksapts.com/floorplans",
    "https://www.belmondapartments.com/floorplans",
    "https://www.lagunavistaapts.com/floorplans",
    "https://orostoneoak.securecafe.com/onlineleasing/mission-rock-residential/floorplans#/",
    "https://www.wolferunapartments.com/floorplans/",
    # dwellat1600.com migrated off RealPage's OLE widget (#k=... URL, 404 now)
    # to a RentCafe/Yardi floorplans grid with per-plan detail pages — same
    # shape as the rest of this Model 4 block. Left model-undetected on
    # purpose (see detect_model()'s /floorplans?(/|$) fallback) so
    # detect_model_from_page() picks the right Model 4 vs 5 variant from the
    # live DOM rather than being pinned again.
    "https://www.dwellat1600.com/floorplans",
    # Model 15 — FloorPlansV3 CMS (div.floorplan-block expand)
    "https://villasatwaterchase.com/Floor-plans.aspx",
    # Model 13 — Catalina-style (floorplanDetailsBtn → table rows)
    "https://www.liveatcatalina.com/floorplans",
    "https://livebh.com/apartments/riverhaus-creekside-apartments/floor-plans/",
    "https://livebh.com/apartments/parc-plaza-apartments/floor-plans/",

    "https://www.liveatwimbledonapts.com/floorplans",
    "https://www.sedonaparkapts.com/floorplans",
    "https://www.thehiddenoaksapartments.com/floorplans",
    "https://www.thelenoxapartments.com/floorplans",
    "https://www.theparkatavanti.com/floorplans",
    "https://www.theparkatverona.com/floorplans",
    "https://www.villasatchaseoaks.com/floorplans",
    "https://www.thelaurelvintagepark.com/floorplans",
    # Model 5 — Entrata unit table + dropdown filter (auto-detected)
    "https://www.echelon99.com/floorplans",
    "https://www.theranchatchampions.com/floorplans/",
    "https://www.theretreatatsteeplechase.com/floorplans",
    "https://www.chandelieraustin.com/floorplans",
    "https://www.trioapartmentsaustin.com/floorplans",
    "https://www.liveathillsidecreek.com/floorplans",
    "https://www.montecitoapartmentsaustin.com/models",
    "https://www.townsgateapt.com/floorplans",
    "https://www.thewestoverapts.com/floorplans",
    "https://www.rivieraonnormandy.com/floorplans",
    "https://www.hardyoakaptssanantonio.com/floorplans",
    "https://www.elevatespringcrossing.com/floorplans",
    "https://www.windsorclubapts.com/floorplans",
    "https://www.myhiddencreek.com/floorplans?utm_source=google_my_business&utm_medium=organic",
    "https://www.cashelspringsapartments.com/floorplans",
    "https://www.theparkatsalerno.com/floorplans/",
    "https://www.grovehtx.com/floorplans",
    "https://www.towncenterlofts.com/floorplans",
    "https://www.thepointeatfairoaks.com/floorplans",
    "https://www.thesummit-apts.com/floorplans",
    "https://www.thewinward.com/floorplans?utm_knock=gmb",
    "https://www.risespringcypress.com/floorplans",
    "https://www.mesquitevillageapartments.com/floorplans",
    "https://www.thecanopyatspringwoodsvillage.com/floorplans",
    "https://www.theretreatatspringapartments.com/floorplans",
    "https://www.liveretreatct.com/floorplans",
    "https://www.tradewinds-apts.com/floorplans",
    "https://www.theplaceatoakhills.com/floorplans",
    "https://www.liveatbriarwood.com/floorplans",
    "https://www.rentsteeplechaseapts.com/floorplans",
    "https://www.thelandingsatcreekside.com/floorplans/#availabilities",
    "https://www.twinoaksapartments.com/floorplans/#availabilities",
    "https://www.chasewoodapts.com/floorplans.aspx",
    "https://www.lakesatcypresswood.com/floorplans.aspx",
    "https://ariumgrovewalk.securecafe.com/onlineleasing/arium-grove-walk/floorplans.aspx",
    "https://ariumcitrusrun.securecafe.com/onlineleasing/arium-citrus-run/floorplans.aspx",
    "https://www.steeplechasedallas.com/floorplans",
    # Model 7 — G5 platform (fp-card → View Details → unit-card detail page)
    "https://www.deerbrookgardens.com/humble/deerbrook-garden/conventional/",
    "https://www.stellamedicalcenter.com/houston/stella-at-the-medical-center/conventional/",
    "https://www.saratogaridgeaustin.com/austin/saratoga-ridge/conventional/",
    "https://www.deerbrookforestapts.com/humble/deerbrook-forest/conventional/",
    "https://www.meadowbrookhumble.com/humble/meadowbrook/conventional/",
    "https://www.citycrossingapts.com/houston/city-crossing/conventional/",
    "https://www.lakewood-apartments.net/tomball/lakewood-apartments/conventional/",
    "https://www.sorrentoattuscanlakes.com/league-city/sorrento-at-tuscan-lakes/conventional/",
    "https://www.amalfiattuscanlakes.com/league-city/amalfi-at-tuscan-lakes/conventional/",
    "https://www.risefossilcreek.com/haltom-city/rise-fossil-creek/conventional/",
    "https://www.riverstonesa.com/san-antonio/riverstone-apartments/conventional/",
    "https://www.livecarmelcreekapts.com/houston/carmel-creek/conventional/",
    "https://www.cedarridgebaytown.com/baytown/cedar-ridge/conventional/",
    # theirisliving.com replatformed (Jul 2026): the old /apartments/tx/...#/
    # SPA URL now redirects to the homepage. The rebuilt Entrata site's own
    # nav links Floor Plans to this /conventional/ path — same shape as the
    # rest of this block, so page detection picks the right strategy.
    "https://www.theirisliving.com/san-antonio/the-iris/conventional/",
    # Model 6 — single-page unit list (auto-detected by /models path)
    "https://www.strattonparkapt.com/models",
    "https://www.mosaicpasadena.com/models",
    "https://www.redpinesapartments.com/models",
    "https://www.vergesummerpark.com/models",
    "https://www.luxeatkaty.com/models",
    "https://www.verde-austin.com/models",
    "https://www.valeapthome.com/models",
    "https://www.botanicapthome.com/models",
    "https://www.sunrisetx.com/models",
    "https://www.aldersmagnolia.com/models",
    "https://www.mosaicatmedical.com/models",
    "https://www.oaksofkingwoodapartments.com/models",
    "https://www.parkatcrystalfalls.com/models",
    "https://www.parklanecypress.com/models",
    "https://www.residencesatgramercy.com/models",
    "https://www.shadowcreekhtx.com/models",
    "https://www.watersidevillageapartments.com/models",
    # Model 9 — MAA portal
    "https://www.maac.com/texas/dallas/maa-remington-hills/?utm_medium=local%20listing&utm_source=google&utm_campaign=gmb&utm_content=website#available-units",
    "https://www.maac.com/texas/houston/maa-cypresswood/#available-units",
    "https://www.maac.com/texas/houston/maa-grand-cypress/?utm_medium=local%20listing&utm_source=google&utm_campaign=gmb&utm_content=website#available-units",
    "https://www.maac.com/texas/houston/maa-ranchstone/",
    "https://www.maac.com/texas/houston/maa-valleywood/?utm_medium=local%20listing&utm_source=google&utm_campaign=gmb&utm_content=website#available-units",
    # Model 11 — Venterra Living
    "https://venterraliving.com/apartments/coles-crossing/#pricing-and-availability",
    "https://venterraliving.com/apartments/carlyle-place-apartments/#pricing-and-availability",
    # Model 12 — MyResman portal
    "https://s2capital.myresman.com/Portal/Applicants/Availability?a=1080&p=4cbd65d7-e580-4ac4-a6c7-9f5e20b917c3&_gl=1*6uwm0k*_gcl_au*MzczMDU0MTM0LjE3NzUwNzkyODg.*_ga*OTQ5MzU1ODY5LjE3NzUwNzkyODg.*_ga_8SMWMMGMWV*czE3NzUwNzkyODgkbzEkZzAkdDE3NzUwNzkyODgkajYwJGwwJGgw&moveInDate=4/1/2026&refreshPricing=true",
    # Model 14 — RealPage iframe widget (#k=)
    "https://1737725.onlineleasing.realpage.com/#k=32900",
    "https://7660225.onlineleasing.realpage.com/#k=93287",
    "https://8105181.onlineleasing.realpage.com/#k=26251",
    "https://8754827.onlineleasing.realpage.com/#k=16392",
    "https://9132387.onlineleasing.realpage.com/#k=29842",

    "https://9292335.onlineleasing.realpage.com/#k=78792",
    "https://liveatjade.com/OnlineLeasing.aspx?oll-source-attribution=Google#k=45252",
    "https://9254794.onlineleasing.realpage.com/#k=34051",
    "https://www.livebayvuetampa.com/apply-now/#k=22261",
    "https://www.theconley.com/leasing/#k=71338",
    "https://www.waterfordtrailsliving.com/apply-now#k=39552",
    "https://www.championsparkhomes.com/content/apply?Search#k=38194",
    "https://www.govillagesofwildwood.com/apartments/oh/fairfield/apply#k=96726",
    "https://9118645.onlineleasing.realpage.com/#k=71773",
    "https://8757588.onlineleasing.realpage.com/#k=14277",
    # Model 8 — RRAC/Repli360

    "https://www.mqdeerfield.net/floor-plans",
    "https://www.theparkatflowermound.com/floor-plans",
    "https://www.reserveatkingwood.com/floor-plans",

]

NORMAL_NAMES = {
    "avenuesatcypress.com": "AVENUES AT CYPRESS",
    'harperatthepark': 'Harper at the Park',
    'sterlingplaceapartments': 'Sterling Place',
    'thevillasatwestroad': 'Villas at West Road',
    'sunblossomwoods': 'Sunblossom Woods',
    'liveatlyndon': 'The Lyndon',
    'canyonhouseapts': 'Canyon House',
    'abbeyresidential': 'Abbey Residential Grant Road',
    'treehouse-austin': 'Treehouse Austin',
    'liveatgracewoods': 'Gracewoods',
    'costabellaapts': 'Costa Bella',
    'thelandingsatcreekside': 'The Landings at Creekside',
    'thelincapartments': 'The Linc',
    'windfernmeadows': 'Windfern Meadows',
    'hilltopatshavano': 'Hilltop at Shavano',
    'arbors-promo': 'Arbors',
    'resortatjeffersonridge': 'Resort at Jefferson Ridge',
    'ranchomirageirvingtx': 'Rancho Mirage Irving',
    'rentanapt.com': 'Lodge at Shavano Park',
    'resortatjeffersonpark': 'Resort at Jefferson Park',
    'islandclubapts': 'Island Club',
    'kelleroaksapartments': 'Keller Oaks',
    'logansmillliving': 'Logans Mill',
    'elandiswaters': 'Elandis Waters',
    'countrysquareapts': 'Country Square',
    'hermosavillageapartments': 'Hermosa Village',
    'stassneysoco': 'Stassney SoCo',
    'chelseaatfallbrook': 'Chelsea at Fallbrook',
    'belvedereatspringwoods': 'Belvedere at Springwoods',
    'liveedgeandstone': 'Edge and Stone',
    'mysouthwestvillage': 'Southwest Village',
    'bellavistaonpark': 'Bella Vista on Park',
    'legendssanantonio': 'Legends San Antonio',
    'harborcovetx': 'Harbor Cove',
    'thestandardatlegacy': 'Standard at Legacy',
    'bellespringbranch': 'Belle Spring Branch',
    'pearceatpavilion': 'Pearce at Pavilion',
    'echelon99': 'Echelon on 99',
    'theranchatchampions': 'Ranch at Champions',
    'theretreatatsteeplechase': 'Retreat at Steeplechase',
    'chandelieraustin': 'Chandelier Austin',
    'trioapartmentsaustin': 'Trio Austin',
    'liveathillsidecreek': 'Hillside Creek',
    'montecitoapartmentsaustin': 'Montecito Austin',
    'townsgateapt': 'Townsgate',
    'thewestoverapts': 'The Westover',
    'rivieraonnormandy': 'Riviera on Normandy',
    'hardyoakaptssanantonio': 'Hardy Oaks',
    'strattonparkapt': 'Stratton Park',
    'watersidevillageapartments': 'Waterside Village',
    'parkatcrystalfalls': 'Park at Crystal Falls',
    'luxeatkaty': 'Luxe at Katy',
    'verde-austin': 'Verde Austin',
    'valeapthome': 'Vale',
    'botanicapthome': 'Botanic',
    'sunrisetx': 'Sunrise',
    'thegroveatsouthwood': 'Grove at Southwood',
    'deerbrookgardens': 'Deerbrook Gardens',
    'stellamedicalcenter': 'Stella at the Medical Center',
    'saratogaridgeaustin': 'Saratoga Ridge',
    'deerbrookforestapts': 'Deerbrook Forest',
    'meadowbrookhumble': 'Meadowbrook',
    'citycrossingapts': 'City Crossing',
    'riverstonesa': 'Riverstone',
    'sorrentoattuscanlakes': 'Sorrento at Tuscan Lakes',
    'amalfiattuscanlakes': 'Amalfi at Tuscan Lakes',
    'risefossilcreek': 'Rise Fossil Creek',
    'lakewood-apartments': 'Lakewood',
    'coles-crossing': 'Coles Crossing',
    'carlyle-place-apartments': 'Carlyle Place',
    'veritas': 'Veritas at Steeplechase',
    'villasatwaterchase': 'Villas at Waterchase',
    'cortland-fossil-creek': 'Cortland Fossil Creek',
    'riverhaus-creekside-apartments': 'Riverhaus Creekside Apartments',
    'sorrento': 'Sorrento Apartments',
    'liveatcatalina': 'Catalina Apartments',
    'liveatwimbledonapts': 'Wimbledon Apartments',
    'belmondapartments': 'Belmond Apartments',
    'villasatchaseoaks': 'Villas at Chase Oaks',
    'avalonatchaseoaksapts': 'Avalon at Chase Oaks',
    'sedonaparkapts': 'Sedona Park',
    'lagunavistaapts': 'Laguna Vista',
    'hiddenridgeirving': 'Hidden Ridge Irving',
    'liveretreatct': 'Retreat at Crosstown',
    'orostoneoak': 'Oro Stone Oak',
    'theparkatverona': 'Park at Verona',
    'creekside-parkcreek': 'Creekside at Park Creek',
    'theparkatavanti': 'Park at Avanti',
    'rentsteeplechaseapts': 'Steeplechase Apartments',
    'thehiddenoaksapartments': 'Hidden Oaks',
    'liveatwindingcreek': 'Winding Creek',
    'thelenoxapartments': 'The Lenox',
    'championsparkhomes': 'Champions Park',
    'londonbelle-apartments': 'London Belle',
    'dwellat1600': 'Dwell at 1600',
    'sanremo-houston': 'San Remo Houston',
    'cashelspringsapartments': 'Cashel Springs',
    'chasewoodapts': 'Chasewood Apartments',
    'maa-ranchstone': 'MAA Ranchstone',
    'maa-valleywood': 'MAA Valleywood',
    'maa-cypresswood': 'MAA Cypresswood',
    'maa-grand-cypress': 'MAA Grand Cypress',
    '9118645': 'Brookfield Houston',
    '8757588': 'Mason Park',
    '1368483': 'One Townecrest',
    '9254794': 'Hidden Ridge Irving',
}


# ── Shared helper ──────────────────────────────────────────────────────────────

def get_property_name(url: str) -> str:
    """Return a display name for a URL, checking both name tables, falling back to domain."""
    for names in (NORMAL_NAMES, ENGRAIN_NAMES):
        for key, name in names.items():
            if key in url:
                return name
    return urlparse(url).netloc.replace('www.', '').split('.')[0]


# ══════════════════════════════════════════════════════════════════════════════
# 🧪 TEST MODE  —  quick smoke test of the phase-1 → cleanup → phase-2 handoff
# ══════════════════════════════════════════════════════════════════════════════
# Set TEST_MODE = True to run only a handful of URLs per scraper (~3-4 min total)
# instead of the full ~258. Use this to verify the Xvfb / make_driver fix without
# paying for a full run. SET BACK TO False before scheduling production runs.
#
# The engrain URLs below are ones that succeeded in the last full run, so if the
# engrain phase fails on them it points at the environment (driver/display), not
# the site. The normal-layout URLs span a few different model types so we confirm
# phase 2 actually starts a working driver after the inter-phase cleanup — the
# exact thing that broke before.
#
# These overrides are intentionally placed at the END of the file so they replace
# the full lists on import without disturbing them. Flip the flag back and the
# originals are used unchanged.

TEST_MODE = False   # diagnostic run config — SET BACK TO False before scheduling production

if TEST_MODE:
    import sys as _sys
    # Complete failure set from the 2026-07-16 full run (7/84 engrain,
    # 22/174 normal), plus one known-good control per phase so an
    # environment-level breakage (driver/display/proxy) is distinguishable
    # from per-site failures.
    ENGRAIN_URLS = [
        "https://callowayatlascolinas.com/floorplans/",              # CONTROL — passed every run today
        # ── the 7 engrain failures ("0 units — no strategy matched") ──
        "https://www.casaazultownhomes.com/availability",            # AppFolio, no sightmap (new URL Jul 2026)
        "https://sightmap.com/embed/x1p8dmddvd6",                    # direct embed — ID possibly rotated
        "https://www.akelius-properties.us/leander-park/floorplans", # RentCafe, map-view sightmap
        "https://www.willowickapt.com/floorplans",                   # RentCafe + SightMap (new member Jul 2026)
        "https://1368483.onlineleasing.realpage.com/#k=95236",       # RealPage OLE in engrain phase
        "https://www.udr.com/dallas-apartments/farmers-branch/the-canal/apartments-pricing/interactive/#/?layers=0,1&beds=1,2",  # UDR interactive map
        "https://www.theayvaapts.com/floorplans/#location",          # sightmap anchor page
    ]
    NORMAL_URLS = [
        "https://www.montecitoapartmentsaustin.com/models",          # CONTROL — M6, passed every run today
        # ── M14 RealPage cluster: iframe never mounts (15 sites) ──
        "https://liveatjade.com/OnlineLeasing.aspx?oll-source-attribution=Google#k=45252",
        "https://9118645.onlineleasing.realpage.com/#k=71773",
        "https://9292335.onlineleasing.realpage.com/#k=78792",
        "https://www.govillagesofwildwood.com/apartments/oh/fairfield/apply#k=96726",
        "https://8754827.onlineleasing.realpage.com/#k=16392",
        "https://www.waterfordtrailsliving.com/apply-now#k=39552",
        "https://1737725.onlineleasing.realpage.com/#k=32900",
        "https://9254794.onlineleasing.realpage.com/#k=34051",
        "https://8757588.onlineleasing.realpage.com/#k=14277",
        "https://7660225.onlineleasing.realpage.com/#k=93287",
        "https://www.livebayvuetampa.com/apply-now/#k=22261",        # iframe mounted once → "no Available buttons"
        "https://8105181.onlineleasing.realpage.com/#k=26251",
        "https://www.theconley.com/leasing/#k=71338",
        "https://9132387.onlineleasing.realpage.com/#k=29842",
        "https://www.championsparkhomes.com/content/apply?Search#k=38194",
        # ── M13 LiveBH: 0 plans since frontend redeploy ──
        "https://livebh.com/apartments/parc-plaza-apartments/floor-plans/",
        "https://livebh.com/apartments/riverhaus-creekside-apartments/floor-plans/",
        # ── M6: page never renders (139-char body) ──
        "https://www.mosaicpasadena.com/models",
        # ── M5→M4: detail pages yield 0 despite "AVAILABLE" labels ──
        "https://www.risefossilcreek.com/haltom-city/rise-fossil-creek/conventional/",
        "https://www.thewestoverapts.com/floorplans",
        # ── M10 apts247: runs clean, returns 0 ──
        "https://www.windingcreekapts.com/floorplans/#floorplans",
        # ── Chronic renderer timeouts through residential proxies ──
        "https://www.maac.com/texas/houston/maa-ranchstone/",
    ]
    print(f"🧪 TEST_MODE ON — {len(ENGRAIN_URLS)} engrain + {len(NORMAL_URLS)} "
          f"normal URLs (set TEST_MODE=False in site_urls.py for full run)",
          file=_sys.stderr)