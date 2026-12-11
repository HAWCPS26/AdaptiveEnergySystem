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
#v(2em)
Kann:
- Bidirektionale Leistungsflüsse (Leistungsfluss lenken), 
- Spannung und Stromart anpassung
- Vorgabenausführung und Datenmeldung
Dadurch wird erreicht:
- Dynamische Lastverteilung und Stabilität Sicherung
- Integration dezentraler Erzeuger, Speicher und Verbraucher.


== Architektur und beteiligte Komponenten
#v(2em)
#image("img/energy_router_function.png")

- AC/DC- und DC/DC-Wandler (Solid-State-Transformer)
- Mess- und Sensorikmodule für elektrische Kenngrößen
- Lokale Regler für Spannungs- und Frequenzstabilisierung
- Kommunikationsschnittstellen für die Daten (Telemetrie an EMS, Steuerbefehle an Geräte)


== Vorschläge zur Erweiterung des OPC-UA-Informationsmodells
#v(2em)


== Mögliche Umsetzung im entstehenden Simulationssystem
#v(2em)
- teilweise sowieso schon umgesetzt
- lukas will mit draw.io diagramm erstellen
- eigene alternative architektur erstellen

Ein Energy Router kann als Leistungsbilanzknoten fungieren und verfügbare Flüsse sowie Grenzen an das EMS melden, wodurch die Steuerung schon ohne physikalische Netzschicht realitätsnäher wird.
