// Team abbreviations for display only (scoreboard badges, compact labels). They never affect data.
// Names are the backend's canonical names; earlier franchise names are listed too, in case they appear.

const ABBREVIATIONS: Record<string, string> = {
  "Chennai Super Kings": "CSK",
  "Deccan Chargers": "DCH",
  "Delhi Capitals": "DC",
  "Delhi Daredevils": "DD",
  "Gujarat Lions": "GL",
  "Gujarat Titans": "GT",
  "Kings XI Punjab": "KXIP",
  "Kochi Tuskers Kerala": "KTK",
  "Kolkata Knight Riders": "KKR",
  "Lucknow Super Giants": "LSG",
  "Mumbai Indians": "MI",
  "Pune Warriors": "PWI",
  "Punjab Kings": "PBKS",
  "Rajasthan Royals": "RR",
  "Rising Pune Supergiant": "RPS",
  "Rising Pune Supergiants": "RPS",
  "Royal Challengers Bangalore": "RCB",
  "Royal Challengers Bengaluru": "RCB",
  "Sunrisers Hyderabad": "SRH",
};

/** "Mumbai Indians" -> "MI"; an unknown name falls back to the initials of its words (at most 4). */
export function teamAbbreviation(name: string): string {
  const known = ABBREVIATIONS[name];
  if (known) return known;
  const initials = name
    .split(/\s+/)
    .filter(Boolean)
    .map((word) => word[0]!.toUpperCase())
    .join("");
  return initials.slice(0, 4) || "?";
}
