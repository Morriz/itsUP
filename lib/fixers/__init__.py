from lib.fixers import add_crowdsec_bouncer_version, rename_ingress

FIXERS_V2_1 = [
    rename_ingress,
    add_crowdsec_bouncer_version,
]
