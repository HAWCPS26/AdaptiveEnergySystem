#import "@preview/touying:0.7.3": *
#import themes.university: *

#show: university-theme.with(
  aspect-ratio: "16-9",
  config-info(
    title: [Energy Router],
    subtitle: [Energy Internet Review Paper],
    author: [Lukas Sebrantke, Danil Khoma and Tom Hert],
    date: datetime(day: 11, month: 12, year: 2026),
    institution: [Faculty of Computer Science and Digital Society],
    logo: image("img/haw_logo.svg", width: 80pt),
  ),
)

#set heading(numbering: "1.1")

#title-slide()

== Grundidee des gewählten Ansatzes
#v(1.5em)
Prinzip (wie ein Router im Internet, nur für Strom):
- Leistungsflüsse lenken (Strom + Daten in Echtzeit)
- Spannung und Stromart anpassen (AC/DC)
- Plug-and-Play für Geräte (An-/Abmelden, Anfragen, Status)
- Netzbetrieb (Grid-Tie) und Inselbetrieb (Islanding)

Dadurch wird erreicht:
- Dynamische Lastverteilung und Stabilitätssicherung
- Integration dezentraler Erzeuger, Speicher und Verbraucher
- Bedarfsgerechte Steuerung (z. B. nach Last, Preis, Verlusten)


== Architektur und beteiligte Komponenten
#align(center, image("img/energy_router_function.png", height: 78%))

---

#v(1em)
Aufbau eines Energy Routers (3 Kernmodule):
- *Leistungselektronik (SST):* AC/DC- und DC/DC-Wandler, Plug-and-Play-Ports, Sensorik (Strom, Spannung)
- *Steuerung & Intelligenz (DGI):* lokale Spannungs-/Frequenzregelung, Microgrid- und Peer-to-Peer-Verteilung
- *Kommunikation:* intern zu Ports, extern zu EMS/anderen Routern (Ethernet, WLAN, ZigBee; z. B. DNP3)

Anforderungen aus den Papern:
- Geringe Latenz (kritische Befehle bis ca. 3 ms)
- Hohe Zuverlässigkeit (Kommunikation ist Hauptausfallquelle)
- Datensicherheit gegen manipulierte Steuerbefehle


== Vorschläge zur Erweiterung des OPC-UA-Informationsmodells
#v(2em)
Neues Objekt `EnergyRouter` (erweitert `PowerAggregator`):
- *Modus & Zustand:* `OperatingMode` (GridTie/Islanding), `State` (Idle/Active/Fault)
- *Flüsse & Grenzen:* `Power`, `ExpectedPower`, `MaxImport`, `MaxExport`, `LineLoss`
- *Ports (je Gerät):* `PortState`, `Connected`, `Power`, `Priority`, `Price`

Neue Methoden:
- `SetOperatingMode(Mode)` –> Netz- oder Inselbetrieb setzen
- `RequestService(PortId, Power)` / `TerminateService(PortId)`
- `SetPowerLimit(PortId, MaxPower)` -> Fluss pro Port begrenzen


== Mögliche Umsetzung im entstehenden Simulationssystem
#v(2em)
// TODO: draw.io Architektur-Diagramm erstellen (Lukas)
Teilweise schon vorhanden:
- *Plug-and-Play:* `discovery` (LDS) erkennt Geräte automatisch
- *Bilanz:* `aggregator` summiert `Power` und `ExpectedPower`
- *Zeitfenster:* `tickgen` (15-min-Ticks) für Scheduling

Erweiterung (logischer Energy Router):
- `aggregator` um Grenzen, Verluste und `Islanding` erweitern
- Prioritäten: `dl`/`tcl` drosseln, `gas-power-station` regeln
- Alternative Architektur: mehrere Router für Teilnetze koppeln


== Literatur
#v(1.5em)
#set text(size: 0.75em)
#bibliography("references.bib", title: none, full: true)

