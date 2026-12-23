"""Reviewed English aliases for the small oncology task. No terminology codes."""

from .clinical import Anatomy, Condition, Drug, LabTest, Procedure, Temporal

VERSION = "dictionary-v1"
ENTRIES = (
    (Condition(name="lesion"), ("lesion", "lesions")),
    (Condition(name="metastasis"), ("metastasis", "metastases")),
    (Condition(name="adenocarcinoma"), ("adenocarcinoma", "adenocarcinomas")),
    (Condition(name="carcinoma"), ("carcinoma", "carcinomas")),
    (Anatomy(site="liver"), ("liver", "hepatic")),
    (
        Anatomy(site="colon"),
        (
            "colon",
            "colonic",
            "cecum",
            "caecum",
            "hepatic flexure",
            "splenic flexure",
        ),
    ),
    (Anatomy(site="sigmoid_colon"), ("sigmoid colon", "sigmoid")),
    (Anatomy(site="rectum"), ("rectum", "rectal")),
    (Anatomy(site="colorectal"), ("colorectal",)),
    (Anatomy(site="bowel"), ("bowel",)),
    (Anatomy(site="margin"), ("margin", "margins")),
    (Anatomy(site="node"), ("node", "nodes", "lymph node", "lymph nodes")),
    (Procedure(name="biopsy"), ("biopsy", "biopsies")),
    (Procedure(name="resection"), ("resection", "resected")),
    (Procedure(name="infusion"), ("infusion", "infused")),
    (Drug(name="oxaliplatin"), ("oxaliplatin",)),
    (LabTest(name="cea"), ("cea", "carcinoembryonic antigen")),
    (Temporal(name="previously"), ("previously", "prior")),
    (Temporal(name="now"), ("now", "currently")),
    (Temporal(name="today"), ("today",)),
    (Temporal(name="next_week"), ("next week",)),
    (Temporal(name="past"), ("past",)),
)
ALIASES = {tuple(alias.split()): entity for entity, names in ENTRIES for alias in names}
MAX_WORDS = max(map(len, ALIASES))
