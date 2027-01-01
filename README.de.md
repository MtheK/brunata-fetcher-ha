# Brunata Nutzerportal (BRUdirekt) für Home Assistant

[English](https://github.com/MtheK/brunata-fetcher-ha/blob/main/README.md) | **Deutsch**

[![CI](https://github.com/MtheK/brunata-fetcher-ha/actions/workflows/ci.yml/badge.svg)](https://github.com/MtheK/brunata-fetcher-ha/actions/workflows/ci.yml)
[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![Version](https://img.shields.io/github/v/release/MtheK/brunata-fetcher-ha?label=Version)](https://github.com/MtheK/brunata-fetcher-ha/releases)
[![Home Assistant](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FMtheK%2Fbrunata-fetcher-ha%2Fmain%2Fhacs.json&query=%24.homeassistant&prefix=%E2%89%A5%20&label=Home%20Assistant&color=41BDF5)](https://www.home-assistant.io)
[![Lizenz](https://img.shields.io/github/license/MtheK/brunata-fetcher-ha?label=License)](https://github.com/MtheK/brunata-fetcher-ha/blob/main/LICENSE)

Heizung, Warmwasser und Kaltwasser aus dem **Brunata-Nutzerportal München**
(nutzerportal.brunata-muenchen.de, App „BRUdirekt“) in Home Assistant, mit allen
früheren Monaten.

![Beispiel-Dashboard mit dem Verbrauch je Monat, je Raum und im Vergleich zur Liegenschaft](https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/dashboard.de.png)

Die Integration ist der Nachfolger des Add-ons
[brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon) und
spricht direkt mit den Datendiensten des Portals. Sie braucht **keinen Browser, kein
Add-on und kein MQTT** und läuft mit jeder Installationsart von Home Assistant.

Ein anderes Portal, zum Beispiel Köln, Hamburg, Minol oder Brunata Online? Siehe
[Andere Portale und Projekte](#andere-portale-und-projekte).

> [!NOTE]
> Dies ist ein inoffizielles Projekt. Es steht in keiner Verbindung zu Brunata und wird
> nicht von Brunata unterstützt. Die Bilder zeigen erfundene Daten und die englische
> Oberfläche. Die Integration gibt es auch auf Deutsch.

## Funktionen

- Ermittelt, was dein Konto bietet (Zähler, Einheiten, Extras), und lässt dich auswählen
- Verbrauch im laufenden Abrechnungszeitraum je Zähler, in kWh oder m³ (Warmwasser in
  beidem, Kaltwasser [auch ohne Warmwasser](#kaltwasser-enthält-das-warmwasser))
- Trägt die **gesamte Historie des Portals** in die Langzeitstatistik ein
  (Energie-Dashboard) und ordnet neue Werte dem Monat zu, zu dem sie gehören
- Optional: letzter Monat, Vorjahr, Prognose, Schätzung für den laufenden Monat,
  witterungsbereinigte Heizung, Werte je Raum, Vergleich mit der Liegenschaft und dem
  Bundesdurchschnitt
- Hält die Sensoren übersichtlich: ein Gerät je Zähler und je Raum, sodass du Räume
  Bereichen zuordnen kannst
- Oder ganz einfach: Der [Light-Modus](#light-modus) hat ein einziges Gerät, nur mit den
  Messwerten
- Benachrichtigt dich, wenn das Portal einen neuen Monat oder einen neuen Zähler hat.
  Neue Räume kommen automatisch dazu
- **Übernimmt die Entitäten beider Add-ons**, mit Verlauf und Statistik
- Behält die letzten Werte, wenn das Portal ausfällt, und sperrt dein Konto nicht durch
  wiederholte Anmeldungen

## Unterstützte Portale

| Portal | Status |
|---|---|
| BRUNATA-METRONA **München** für Bewohner: nutzerportal.brunata-muenchen.de (BRUdirekt) | unterstützt |
| München für Hausverwaltungen: portal.brunata-muenchen.de | nicht unterstützt, andere Konten. Bewohner können diese Adresse eingeben, sie führt zur oberen |
| Jedes andere Portal mit demselben System | keines bekannt. Gib die Adresse bei der Einrichtung ein, sie wird geprüft, bevor du Zugangsdaten eingibst |

Alle anderen bekannten Portale nutzen andere Systeme. Für die meisten davon gibt es
[andere Projekte](#andere-portale-und-projekte).

## Installation

Benötigt Home Assistant 2026.5 oder neuer.

1. Öffne die Integration in deinem Home Assistant und bestätige, dass das Repository
   hinzugefügt wird:

   [![Integration in deinem Home Assistant öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MtheK&repository=brunata-fetcher-ha&category=integration)

   Verlangt Home Assistant vorher eine Verbindung zu GitHub, stelle sie her und klicke
   dann noch einmal auf den Knopf.

   Oder füge `https://github.com/MtheK/brunata-fetcher-ha` mit dem Typ *Integration*
   selbst hinzu:
   - Home Assistant 2026.11 oder neuer: *Einstellungen → Marketplace → Über Link hinzufügen*
   - Ältere Versionen: HACS → ⋮ → *Benutzerdefinierte Repositories*
2. **Brunata Nutzerportal (BRUdirekt)** herunterladen. Ein Neustart ist nur nötig, wenn
   Home Assistant ihn unter *Einstellungen → Reparaturen* verlangt, zum Beispiel nach
   einem Update
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen →* **Brunata Nutzerportal**

Nach der Anmeldung zeigt die Einrichtung, was sie in deinem Konto gefunden hat:

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/setup.de.png" width="420" alt="Einrichtungsdialog mit den im Portal gefundenen Werten und den wählbaren Sensoren">

## Umstieg von einem Add-on

Beide Add-ons werden erkannt: das ursprüngliche
[MtheK/brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon) und
das darauf aufbauende
[ChristophHornung/brunata-fetcher-ha-addon](https://github.com/ChristophHornung/brunata-fetcher-ha-addon).

1. Lege ein Backup an.
2. Installiere die Integration, aber deinstalliere das Add-on noch nicht.
3. Füge die Integration hinzu. Sie findet die Entitäten des Add-ons und zeigt deren
   Werte neben denen des Portals.
4. Lass *Add-on beenden und Autostart ausschalten* an und bestätige. Fehlt der
   Schalter, ist das Add-on schon beendet, oder es läuft auf einem anderen System.
   Dann beende es dort unter *Einstellungen → Apps* (so heißen Add-ons inzwischen in
   Home Assistant) und schalte *Beim Systemstart starten* aus.
5. Wenn alles gut aussieht, deinstalliere das Add-on. Wenn sonst nichts Mosquitto
   nutzt, kannst du es auch entfernen.

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/takeover.de.png" width="420" alt="Dialog mit den Entitäten des Add-ons und ihren alten und neuen Werten">

Die neuen Sensoren bekommen **dieselben Entitäts-IDs**. Dashboards, Automationen, Verlauf
und Statistik laufen weiter. Mit ✗ markiert die Liste im Dialog Entitäten, die entfernt
werden, zum Beispiel weil du den passenden Sensor nicht ausgewählt hast.

*Vorhandene Statistik angleichen* ersetzt die Statistik des Add-ons durch die Werte des
Portals und ergänzt die Monate vor dem Add-on. Ohne diese Option bleiben vorhandene
Statistiken unverändert und bekommen keine Historie. Du kannst sie auch später
einschalten.

Du musst dich nicht sofort entscheiden: Schalte *Entitäten des Add-ons weiterführen* aus,
um beide nebeneinander laufen zu lassen und zu vergleichen.

### Was sich ändert

| | Diese Integration | Add-on von MtheK (0.2) | Add-on von C. Hornung (0.4.2) |
|---|---|---|---|
| Liest das Portal mit | direkten Anfragen | einem Browser im Container | direkten Anfragen |
| Läuft mit | jeder Installationsart | nur mit dem Supervisor, z. B. Home Assistant OS | nur mit dem Supervisor, z. B. Home Assistant OS |
| Braucht außerdem | – | MQTT-Broker | MQTT-Broker |
| Speicherplatz | 0,2 MB | 2 GB | 0,25 GB |
| Frühere Monate | ja | – | ja |
| Räume, Witterungsbereinigung, Schätzung, Vergleich | ja | – | ja |

Die Größen der Add-ons gelten für die entpackten Images, ohne den MQTT-Broker.

Die Integration deckt ab, was beide Add-ons bieten. Einige Dinge sind absichtlich anders
als im Add-on von Christoph Hornung:

- Dort enthalten die Summen eine **Schätzung für den laufenden Monat**. Hier enthalten
  sie nur veröffentlichte Monate, und die Schätzung ist ein eigener Sensor. Deshalb
  sind die Werte nach dem Umstieg niedriger. Die Statistik läuft weiter, ohne etwas
  doppelt zu zählen: Die Schätzung wird einmal zurückgenommen.
- Dort wird die Historie auf die Tage eines Monats verteilt. Hier steht jeder Monat in
  seiner letzten Stunde, außer du schaltest *Monatsverbrauch auf die Tage verteilen* ein.
- Der Kaltwasser-Vergleich für einen einzelnen Monat zeigt den letzten veröffentlichten
  Monat.
- Es gibt keinen Sensor für den Zeitpunkt des nächsten Abrufs. Wenn das Portal längere
  Zeit nicht gelesen werden kann, ersetzt eine Meldung unter *Einstellungen → Reparaturen*
  den Problemsensor.

### Umstieg von einer anderen Integration

Für die [anderen Integrationen für München](#münchen) gibt es keinen Assistenten, und du
brauchst ihn auch kaum: Diese Integration liest alle Monate, die das Portal noch hat.
Wähle die neuen Sensoren im Energie-Dashboard und in deinen Karten aus. Oder entferne
zuerst die andere Integration und benenne die neuen Entitäten in die alten IDs um.

## Entitäten

Die Wohnung ist ein Gerät mit dem Datenstand und den Schaltflächen. Darunter sind Heizung,
Warmwasser, Kaltwasser und jeder Raum eigene Geräte. Der Bereich, den du einem Raum im
Add-on zugeordnet hast, bleibt erhalten.

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/devices.de.png" width="600" alt="Geräte der Integration: die Wohnung, Heizung, Warmwasser, Kaltwasser und drei Räume">

### Light-Modus

Wenn du nur die Messwerte möchtest, schalte bei der Einrichtung oder später in den
Einstellungen der Integration den *Light-Modus* ein. Dann gibt es nur das Gerät der
Wohnung mit dem Verbrauch der gewählten Zähler, dem Datenstand, dem letzten Abruf und den
Schaltflächen:

| | Normaler Modus | Light-Modus |
|---|---|---|
| Geräte | die Wohnung, jeder Zähler, jeder Raum | die Wohnung |
| Verbrauch jedes Zählers, Energie-Dashboard, Historie, Benachrichtigung | ja | ja |
| Witterungsbereinigte Heizung, zusätzliche Sensoren, Räume | falls gewählt | – |

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/light.de.png" width="500" alt="Das einzige Gerät im Light-Modus mit Kaltwasser, Heizung und Warmwasser">

Du kannst jederzeit wechseln. Die Verbrauchssensoren behalten ihre Entitäts-IDs und ihre
Statistik. Die anderen Sensoren werden entfernt und kommen mit denselben IDs zurück, wenn
du den Light-Modus ausschaltest, denn deine Auswahl bleibt gespeichert.

### Sprache

Die Namen der Sensoren und Geräte und die Benachrichtigungen haben die Sprache von Home
Assistant, also Deutsch oder sonst Englisch. Mit *Sprache der Sensoren* kannst du
stattdessen Deutsch oder Englisch wählen, bei der Einrichtung oder später in den
Einstellungen der Integration. Zu jeder Auswahl steht ein Name als Beispiel. Die Namen
ändern sich erst, wenn du den Dialog mit „OK“ bestätigst. Entitäts-IDs, die es schon gibt,
ändern sich nicht, also laufen Dashboards und Automationen weiter. Die Dialoge haben die
Sprache deines Home-Assistant-Profils.

### Liste

Welche Entitäten es gibt, hängt von deinem Konto und deiner Auswahl ab:

| Entität | Bemerkung |
|---|---|
| Heizung, Warmwasser, Kaltwasser | Verbrauch seit Beginn des Abrechnungszeitraums. Geeignet für das Energie-Dashboard |
| Kaltwasser ohne Warmwasser | Kaltwasser minus Warmwasser (m³), von der Integration berechnet. Nur wenn das Portal beides in m³ hat. Geeignet für das Energie-Dashboard, mit Historie, auch im Light-Modus |
| … Letzter Monat | Verbrauch des letzten veröffentlichten Monats. Attribut: der Monat |
| … Vorjahr | Dieselben Monate des vorigen Zeitraums |
| … Prognose | Schätzung des Portals für den ganzen Zeitraum |
| … Laufender Monat geschätzt | Schätzung des Portals für den laufenden Monat, nicht gemessen. Ein eigener Sensor, nie Teil des Verbrauchs oder der Statistik |
| Heizung Witterungsbereinigt | Vom Portal berechnet, um milde und kalte Jahre zu vergleichen. Mit Historie |
| … Durchschnitt Liegenschaft | Meist je m² oder je Wohnung. Attribute: eigener Wert und Bundesdurchschnitt in derselben Einheit |
| … Bundesdurchschnitt | Vergleichswert des Portals je m² seit Beginn des Zeitraums, in ganzen Zahlen. Nur für Heizung und Warmwasser in kWh |
| … Im Hausvergleich | Eigener Wert in Prozent des Durchschnitts seit Beginn des Zeitraums, von der Integration berechnet. Das Portal rundet Heizung und Warmwasser auf ganze Zahlen, daher ist der Wert am Jahresanfang ungenau. Mit Historie |
| … Im Hausvergleich letzter Monat | Nur der letzte veröffentlichte Monat. Nur für Kaltwasser, weil die anderen Werte des Portals zu ungenau sind. Mit Historie |
| … *Raum* | Nur wenn das Portal Werte je Raum hat. In kWh, berechnet aus dem Anteil des Raums, optional witterungsbereinigt. Mit Historie, jeder Monat mit seinem eigenen Anteil. Attribute: Anteil und ursprünglicher Wert |
| Datenstand | Letzter Tag, den die Daten abdecken |
| Letzter erfolgreicher Abruf | Diagnose |
| Jetzt abrufen, Historie neu aufbauen | Schaltflächen. Die zweite liest alle Abrechnungszeiträume neu, z. B. nach einer Korrektur |

### Kaltwasser enthält das Warmwasser

Das Portal zählt Kaltwasser- und Warmwasserzähler zusammen und zeigt die Summe als
Kaltwasser. Quelle: [FAQ von Brunata](https://www.brunata-metrona.de/bewohner/verbrauch-und-abrechnung/unterjaehrige-verbrauchsinformation-uvi/nutzerhilfe-zur-uvi/faq-rubriken-in-der-uebersicht/), abgerufen am 29.12.2026.

Damit Warmwasser im Energie-Dashboard nicht doppelt zählt, wähle als Wasserquelle eine
dieser Möglichkeiten:

| Wasserquellen | Ergebnis |
|---|---|
| nur **Kaltwasser** | das gesamte Wasser |
| **Kaltwasser ohne Warmwasser** und **Warmwasser m³** | beides getrennt, mit demselben Preis je m³ |

## Gut zu wissen

- Das Portal hat **einen Messwert pro Monat**, veröffentlicht einige Zeit nach dem
  Monatsende. Tageswerte lassen sich nicht abrufen. Eine Abfrage pro Tag reicht.
- In der Statistik steht der Verbrauch eines Monats in der letzten Stunde des Monats,
  weil die wirkliche Verteilung unbekannt ist. *Monatsverbrauch auf die Tage verteilen*
  teilt ihn stattdessen gleichmäßig auf. Die Tageswerte sind dann berechnet, nicht
  gemessen, und die Monatssummen bleiben gleich. Du kannst jederzeit wechseln.
- Jahre, die das Portal nicht mehr aufführt, bleiben in der Statistik. Auch *Historie neu
  aufbauen* kann sie wiederherstellen, solange du die Integration nicht entfernst.
- Bei aktivem Import und einem **festen Preis** im Energie-Dashboard kannst du unter
  *Historie und Statistik* die Option *Historische Kosten* einstellen:
  - **Aus** (Standard): Home Assistant bucht die Kosten in dem Monat, in dem das Portal
    den Verbrauch veröffentlicht.
  - **Fehlende und neue Monate eintragen**: ergänzt alte Monate zum aktuellen Preis und
    ordnet neue dem Verbrauchsmonat zu. Schon gebuchte Kosten bleiben, auch nach einer
    Preisänderung.
  - **Alle Monate immer zum aktuellen Preis**: überschreibt alle importierten Monate, auch
    nach jeder Preisänderung.

  Es zählt der Preis am Tag der Veröffentlichung. Trage einen neuen Preis also erst ein,
  wenn der letzte Monat mit dem alten Preis da ist. Preisentitäten und separate
  Kostensensoren bleiben unberührt. Nach einer Preisänderung im Energie-Dashboard dauert
  es etwa zehn Minuten, bis die Kosten vollständig sind.
- Ab Home Assistant 2027.1 gibt es im Energie-Dashboard die eigene Quelle *Wärme*. Sind
  Heizung und Warmwasser als Gas in kWh eingetragen, bietet Home Assistant den Umzug
  dorthin an. Kosten und eingetragene Preise bleiben erhalten.
- Für jeden Abrechnungszeitraum kannst du eigene Preise eintragen, auch nachträglich,
  wenn die Abrechnung da ist: Schaltfläche *Preise eintragen* auf der Seite der
  Integration. Die Kosten des ganzen Zeitraums werden damit neu berechnet.
  - Voraussetzung: *Historische Kosten* ist eingeschaltet, und die Zähler haben einen
    festen Preis im Energie-Dashboard. Der gilt für alle Zeiträume ohne eigenen Preis.
  - Löschst du einen Preis wieder, bleiben die damit berechneten Kosten stehen. Nur *Alle
    Monate immer zum aktuellen Preis* ersetzt sie durch den Preis aus dem
    Energie-Dashboard.
  - Eine **Grundgebühr** kannst du auf zwei Arten erfassen, aber nicht auf beide zugleich,
    sonst zählt sie doppelt:
    - **Eingerechnet** (Gesamtkosten ÷ Verbrauch): Die Jahressumme stimmt. Monate mit
      viel Verbrauch enthalten aber mehr Grundgebühr als Monate mit wenig.
    - **Als Fixkosten** im Energie-Dashboard, ab Home Assistant 2027.1: Home Assistant
      bucht sie gleichmäßig pro Tag, Monat oder Jahr, aber erst ab dem laufenden
      Zeitraum. Der Preis im Energie-Dashboard darf sie dann nicht mehr enthalten.

  <img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/prices.de.png" width="420" alt="Formular mit den Preisen je Zähler und Abrechnungszeitraum">
- Die Integration braucht eine Anmeldung pro Abruf und eine für die Einrichtung.
- Räume und Vergleiche früherer Monate werden nach der Einrichtung im Hintergrund
  gelesen, weil das Portal für jeden Monat eine Anfrage braucht. Das dauert etwa eine
  Minute.
- Nach einem unklaren Anmeldeproblem gibt es nur einen Versuch pro Abrufintervall. Nach
  drei Versuchen, oder sofort bei falschem Passwort, bittet Home Assistant dich um eine
  neue Anmeldung und versucht es nicht weiter. Das schützt dein Konto vor einer Sperre.

## Beispiele

### Verbrauch je Monat

*Dashboard bearbeiten → Karte hinzufügen → Manuell*. Verwende die IDs deiner eigenen
Entitäten:

```yaml
type: statistics-graph
title: Heizung je Monat
chart_type: bar
period: month
days_to_show: 730
stat_types:
  - change
entities:
  - entity: sensor.brudirekt_heizung
    name: Heizung
```

Für die Räume führe alle unter `entities` auf und verwende `chart_type: bar-stack`.

Für die Kosten die Kostensensoren eintragen, die Home Assistant für die Preise im
Energie-Dashboard anlegt, z. B. `sensor.brudirekt_heizung_cost`. Mit *Fehlende und neue
Monate eintragen* zeigt die Karte auch die Monate vor der Einrichtung:

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/costs.de.png" width="500" alt="Kosten je Monat für Heizung, Warmwasser und Kaltwasser">

### Nachricht aufs Handy

*Bei neuen Werten benachrichtigen* zeigt eine Benachrichtigung in Home Assistant:

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/notification.de.png" width="420" alt="Benachrichtigung in Home Assistant mit dem Verbrauch des neuen Monats">

Für eine Nachricht aufs Handy lege eine Automation an:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.brudirekt_datenstand
    not_from: [unknown, unavailable]
    not_to: [unknown, unavailable]
actions:
  - action: notify.mobile_app_dein_handy
    data:
      title: Brunata
      message: >-
        Heizung letzter Monat: {{ states('sensor.brudirekt_heizung_letzter_monat', with_unit=True) }}
```

## Fehlerbehebung

- **Das Portal ist nicht erreichbar / Anmeldung abgelehnt:** Versuche, dich im Browser
  anzumelden. Das Portal hat manchmal einige Tage lang Störungen. Die Sensoren behalten
  ihre Werte.
- **Ein Sensor fehlt in den Einstellungen:** ⋮ → *Neu konfigurieren* auf der Seite der
  Integration meldet sich neu an und prüft, was das Portal für dein Konto hat. Danach
  bieten die Einstellungen es an.
- **Die Historie fehlt:** Sie wird eingetragen, nachdem der Recorder den neuen Sensor
  gesehen hat. Das dauert etwa zehn Minuten. Sensoren, die vom Recorder ausgeschlossen
  sind, haben keine Statistik.
- **„Historie nicht eingetragen“:** Es gibt ältere Statistiken mit derselben Entitäts-ID.
  Schalte in den Einstellungen der Integration *Vorhandene Statistik angleichen* ein.
- **Die Statistik sieht falsch aus:** Drücke *Historie neu aufbauen*. Das liest alle
  Abrechnungszeiträume neu und korrigiert den Verbrauch jedes Monats, auch wenn die
  Statistik gelöscht wurde. Es löscht selbst nichts. Das dauert etwa zehn Minuten.
- **Etwas anderes:** Bitte eröffne ein
  [Issue](https://github.com/MtheK/brunata-fetcher-ha/issues) und hänge die Diagnose an
  (Gerät → *Diagnosedaten herunterladen*). Sie enthält keine Kennungen, Adressen,
  Verbrauchswerte oder Zugangsdaten.

## Datenschutz

Die Zugangsdaten sind in Home Assistant gespeichert und werden nur an das gewählte Portal
gesendet. Es gibt keine anderen Verbindungen.

## Andere Portale und Projekte

„Brunata“ und „Minol“ sind mehrere unabhängige Portale mit verschiedenen Systemen. Ein
Konto des einen funktioniert nicht bei einem anderen. An der Adresse deines Portals
erkennst du, welches du hast:

| Portal | Adresse | System |
|---|---|---|
| [München](#münchen) | nutzerportal.brunata-muenchen.de | BRUdirekt |
| [Köln](#köln-und-hürth) | online.brunata-koeln.de | BRUNATA-Online-Portal |
| [Hürth](#köln-und-hürth) | online.brunata-huerth.de | BRUNATA-Online-Portal |
| [Hamburg](#hamburg) | portal.brunata-hamburg.de | BRUNATA-Online-Portal, neuere Variante |
| [Dänemark und andere Länder](#dänemark-und-andere-länder) | online.brunata.com | Brunata Online |
| [Minol](#minol) | webservices.minol.com<br>portal.minol.com | Minol |
| Luxemburg | portal.brunata.lu | eigene App, kein Projekt bekannt |

Die Projekte sind unabhängig. Die Listen beruhen auf ihren Beschreibungen und ihrem Code
im Dezember 2026, getestet wurden sie hier nicht. Steht nichts dabei, ist ein Projekt eine
Integration für Home Assistant. Fehlt eines oder ist etwas veraltet? Bitte eröffne ein
[Issue](https://github.com/MtheK/brunata-fetcher-ha/issues).

### München

Alle lesen dieselben Datendienste des Portals (SAP UI5, OData), ohne Browser:

| Projekt | Art | Kaltwasser | Räume | Frühere Monate in der Statistik |
|---|---|---|---|---|
| **Diese Integration** | Integration | ja | ja | der Sensoren selbst, in der letzten Stunde des Monats oder auf seine Tage verteilt |
| [klaffka/brunata-nutzerportal](https://github.com/klaffka/brunata-nutzerportal) | Integration | – | ja | – |
| [theomega/ha-brunata-muenchen](https://github.com/theomega/ha-brunata-muenchen) | Integration | ja | – | getrennt, auf die Stunden verteilt |
| [IPIROIPIHIECY/HA-Brunata](https://github.com/IPIROIPIHIECY/HA-Brunata) | Integration | ja | ja | getrennt |
| [fjfricke/brunata](https://github.com/fjfricke/brunata) | Integration | – | ja | getrennt |
| [ChristophHornung/brunata-fetcher-ha-addon](https://github.com/ChristophHornung/brunata-fetcher-ha-addon) | Add-on, MQTT | ja | ja | der Sensoren selbst, auf die Tage verteilt |

Andere Projekte für dieses Portal:

- [fjfricke/brunata-api](https://github.com/fjfricke/brunata-api): Python-Client
- [MtheK/brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon): Add-on, Vorgänger dieser Integration, nicht mehr gepflegt

### Köln und Hürth

Web-App mit eigenem Datendienst:

- [baku404/brunata-koeln-ha](https://github.com/baku404/brunata-koeln-ha)
- [aliko100/brunata-connect](https://github.com/aliko100/brunata-connect): Integration, installiert dazu ihr eigenes Add-on
- [alexanderhorner/heat-water-meter](https://github.com/alexanderhorner/heat-water-meter): eigenes Dashboard, ohne Home Assistant

### Hamburg

Wie Köln und Hürth, aber neuer und mit „Kein Roboter“-Prüfung bei der Anmeldung:

- [StevenKRT/brunata-hamburg-ha](https://github.com/StevenKRT/brunata-hamburg-ha)

### Dänemark und andere Länder

REST-Schnittstelle mit Keycloak-Anmeldung:

- [MSL-DA/brunata_online](https://github.com/MSL-DA/brunata_online)
- [patricklind/brunata-to-home-assistant](https://github.com/patricklind/brunata-to-home-assistant)
- [maxxkrakoa/home-assistant-brunata-online](https://github.com/maxxkrakoa/home-assistant-brunata-online)
- [rien/brunata](https://github.com/rien/brunata)
- [jjunker/ha-brunata-online](https://github.com/jjunker/ha-brunata-online)
- [moskms/Brunata](https://github.com/moskms/Brunata)
- [vondk/brunata_hacs](https://github.com/vondk/brunata_hacs)
- [luttermann/brunata_online](https://github.com/luttermann/brunata_online): nur API

### Minol

SAP NetWeaver mit Azure-B2C-Anmeldung:

- [weena12/ha-minol](https://github.com/weena12/ha-minol)
- [jimjaeger/ha-minol](https://github.com/jimjaeger/ha-minol)
- [andyblenk/ha-minol-verbrauchsanzeige](https://github.com/andyblenk/ha-minol-verbrauchsanzeige)
- [BastiOfBerlin/ha-minol](https://github.com/BastiOfBerlin/ha-minol)
- [Asdoos/Minol](https://github.com/Asdoos/Minol)
- [Gr4ph1xZ/Minol-MQTT-Bridge](https://github.com/Gr4ph1xZ/Minol-MQTT-Bridge): Add-on
- [23Phantom08/ha_addons](https://github.com/23Phantom08/ha_addons): Add-on

## Entwicklung

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
ruff check . && ruff format --check .
```

Die Tests laufen gegen ein nachgebautes Portal (`tests/fake_portal.py`) mit erfundenen
Daten. Committe niemals echte Antworten des Portals. Änderungen an der README gehören in
beide Sprachen.

## Dank

- [@ChristophHornung](https://github.com/ChristophHornung) hat das Add-on viel
  weiter entwickelt. Diese Integration übernimmt dankbar Funktionen daraus: Räume,
  Witterungsbereinigung, die Schätzung für den laufenden Monat und den Vergleich mit der
  Liegenschaft. Die
  [Dokumentation des Portals](https://github.com/ChristophHornung/brunata-fetcher-ha-addon/blob/main/docs/portal-api.md)
  in jenem Projekt war eine große Hilfe.
- [@Elenjen](https://github.com/Elenjen) hatte in einem Pull Request für das Add-on die
  Idee zur Monatsstatistik.
- [@Largelos](https://github.com/Largelos) hatte die Idee zu den Kosten für die Historie
  und hat die erste Fassung davon geschrieben.
- Zwei Ideen stammen aus anderen Integrationen für München: neue Räume automatisch
  ergänzen aus
  [klaffka/brunata-nutzerportal](https://github.com/klaffka/brunata-nutzerportal) und
  Monate behalten, die das Portal nicht mehr nennt, aus
  [theomega/ha-brunata-muenchen](https://github.com/theomega/ha-brunata-muenchen).
- Alle, die Probleme und Ideen zum Add-on gemeldet haben.

## Lizenz

[MIT](LICENSE)
