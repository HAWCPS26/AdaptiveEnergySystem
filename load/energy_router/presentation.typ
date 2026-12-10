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

== Architektur und beteiligte Komponenten
#v(2em)
#image("img/energy_router_function.png")

== Vorschläge zur Erweiterung des OPC-UA-Informationsmodells
#v(2em)

== Mögliche Umsetzung im entstehenden Simulationssystem
#v(2em)
- teilweise sowieso schon umgesetzt
- lukas will mit draw.io diagramm erstellen
- eigene alternative architektur erstellen
