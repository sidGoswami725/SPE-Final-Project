"""Team and venue name standardisation (docs/contracts.md, section 1, "Cricket rules").

Each mapping goes from a raw Cricsheet name to the standard name. A name that is not listed is already
standard and is returned unchanged; that includes unknown teams and venues.
"""

# Franchises renamed while keeping their identity map to the current name. Different franchises stay
# separate even if they share a city: Deccan Chargers is not Sunrisers Hyderabad, Gujarat Lions is not
# Gujarat Titans, and Pune Warriors / Kochi Tuskers Kerala are defunct teams kept as they are.
TEAM_ALIASES: dict[str, str] = {
    "Delhi Daredevils": "Delhi Capitals",
    "Kings XI Punjab": "Punjab Kings",
    "Royal Challengers Bangalore": "Royal Challengers Bengaluru",
    "Rising Pune Supergiants": "Rising Pune Supergiant",
}

# Spelling/city variants and renamed grounds map to the ground's current Cricsheet name.
# 'Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh' (Mullanpur) is a different
# ground from the PCA IS Bindra Stadium in Mohali and is deliberately not listed.
VENUE_ALIASES: dict[str, str] = {
    "M Chinnaswamy Stadium, Bangalore": "M Chinnaswamy Stadium, Bengaluru",
    "Feroz Shah Kotla, Delhi": "Arun Jaitley Stadium",
    "Sardar Patel Stadium, Motera, Ahmedabad": "Narendra Modi Stadium, Ahmedabad",
    "Punjab Cricket Association Stadium, Mohali, Chandigarh":
        "Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh",
    "Subrata Roy Sahara Stadium, Pune": "Maharashtra Cricket Association Stadium, Pune",
}


def standard_team(raw: str) -> str:
    return TEAM_ALIASES.get(raw, raw)


def standard_venue(raw: str) -> str:
    return VENUE_ALIASES.get(raw, raw)
