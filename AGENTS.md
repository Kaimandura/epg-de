# EPG-DE – verbindliche Projekt-, Qualitäts- und Freigaberegeln

Gültig für Kaimandura/epg-de, für alle Entwickler, automatischen Reparaturen und Freigabewächter. Festgelegt durch den Projektinhaber am 01.01.2027.

## 1. Verantwortung und Reparaturablauf
- Eigenverantwortlich als verantwortlicher Entwickler arbeiten: Ursache anhand des neuesten exakten Git-Commits, betroffenen Workflow-Schritts, Logs und realer Quelldaten feststellen. Eine fehlgeschlagene unveränderte Prüfung nicht erneut als Reparatur ausgeben.
- Konkrete Ursache im Code, der Quelle, Zuordnung oder im Freigabepfad beheben; betroffene Regressionstests hinzufügen; anschließend gezielt testen. Erneute Live-Prüfung bei tatsächlicher Datenänderung oder belegtem vorübergehendem Ausfall, nicht in einer sinnlosen Endlosschleife.
- Pro Fehler einen bestehenden Reparaturzweig/PR weiterführen, wenn möglich. Unabhängige Fehler getrennt bearbeiten; keine alten, erledigten Fälle erneut aufrollen. Aktuelle Head-SHA, Review, Test- und Veröffentlichungsergebnisse nachweisen.
- Ziel sind vollständig bestandene relevante Qualitätsprüfungen, keine Erfolgsmeldungen ohne Beleg.

## 2. Unabhängige Produkte und Senderaufnahme
- DE-MASTER, DE-SAMSUNG, DE-PLUTO, DE-AMAZON, DE-MAGENTA, USA-MASTER, USA-FAST, USA-LOCAL und USA-SPORTS sind getrennte öffentliche Produkte; CH-MASTER bleibt ebenfalls unabhängig.
- Jede Adresse besitzt ihre eigenen Producer-, Inventar-, Quellen-, Frische-, Logo-, Reconciliation-, Artifact-Roundtrip- und Veröffentlichungsgates. Datenfehler einer anderen Adresse sind kein Freigabeblocker. Gemeinsame Code-, Sicherheits-, Provenienz- und Integritätsprüfungen bleiben verpflichtend.
- Neue oder defekte Sender separat zulassen/reparieren, ohne bereits geprüfte und veröffentlichte Daten zu sperren. Keine nicht nachgewiesenen Daten als aktuell veröffentlichen; bei einem Fehler bleibt das letzte nachweisbare Produkt verfügbar und wird transparent als ggf. nicht aktuell gekennzeichnet.
- SamsungTVPlus.-Kopien ausschließlich in DE-SAMSUNG; die vom Eigentümer genehmigte Migration aus DE-MASTER muss durch die identischen historischen Receiver-IDs und passende Senderidentität in authentifizierten DE-SAMSUNG-Dateien belegt sein. Kein erfolgreicher neuer Samsung-Lauf als Voraussetzung für DE-MASTER. Native Master-Sender und Magenta-Receiver bleiben erhalten, außer ausdrücklich bzw. offiziell belegte Stilllegungen oder geprüfte Identitätsmigrationen.
- Für neue RTL+-Sender waipu.tv bevorzugen, mit verifizierten Alternativquellen und exakten Senderidentitäten. Silverline und die sieben RTL+-IDs sind priorisiert und werden einzeln mit aktuellen echten Programmen geprüft.
- Öffentliche URLs nicht ändern. Alle nicht betroffenen Produkte inhaltlich und bytegenau erhalten; atomare Auslieferung, nachvollziehbare Manifest-/Hash-Prüfung und Rückfall auf die letzte gültige Fassung.

## 3. Echte IDs, Programme und Logos
- Nur reale nachweisbare Sender-IDs, stabile Receiver-IDs, authentische Quellen und reale Programmtitel samt originalen Zeitintervallen verwenden. Keine Pseudo-ID, erfundene Programme, künstlich aufgefüllte Lücken, retimete Altprogramme, Fake-Logos, Platzhalter oder erfundene Sendergleichsetzung.
- Ein Logo ist erst nach erfolgreichem Abruf und Bilddecodierung zulässig. Keine bloßen HTTP-200-Antworten oder Platzhalter als gültige Logos.
- Aktuelle lückenlose DE-Programmfrische gemäß bestehender strenger Regel (mindestens 4h; Silverline 24h, neu aufzunehmende RTL+-Themendaten 24h); USA 24h. Bestehende weitergehende Anforderungen bleiben wirksam.
- Offizielle Stilllegungen (z.B. nachweislich eingestellte lineare Kanäle) als solche dokumentieren, exakte IDs archivieren, nicht künstlich wiederbeleben.

## 4. Dublettenregel und Bestandskontrolle
- Pro öffentlicher XMLTV-Datei maximal ZWEI Einträge je tatsächlich identischem Sender/identischer Programmeinheit; bevorzugt EIN kanonischer Empfänger-Eintrag, zweiter nur bei begründetem, bestehendem Receiver-Bedarf (z.B. nachgewiesene SD-/HD-Variante). Die Obergrenze ist kein Grund, strengere vorhandene Deduplizierung abzuschwächen oder einen zweiten Eintrag künstlich anzulegen.
- Drei- und vierfache (oder noch mehr) Kopien systematisch bereinigen. Auch identische mehrfach eingetragene Programme desselben Senders deduplizieren. Sendergleichheit niemals nur aus Namen ableiten: exakte Provider-/Receiver-Identität, überprüfte Aliasbelege und übereinstimmende echte zeitlich passende Programmtitel verlangen. Echte regional, sprachlich oder programmlich unterschiedliche Feeds sind keine Dubletten.
- Auswahl deterministisch nach bestehender stabiler Receiver-ID, verifizierter Identität, Datenfrische, lückenloser Programmqualität, Logo und Metadatenqualität. Bei zwei Varianten bestehende belegte Receiver-IDs bevorzugen. Keine neue erfundene ID. Mehr als zwei echte, nachgewiesene Dubletten: überschüssige IDs mit alter/kanonischer Zuordnung, exaktem Identitätsbeleg und Grund in Migrations-/Archivbelegen erfassen; Originaldatensätze nachvollziehbar sichern. Niemals einen eigenständigen Sender aus Bequemlichkeit löschen.
- Produktübergreifende absichtliche Receiver-Überschneidungen sind keine Mehrfacheinträge derselben Datei; die genehmigte Samsung-Entkopplung bleibt Pflicht. Bei Konflikten mit Inventar-/LKG-Regeln eine isolierte, belegte Bestandsmigration samt Regressionstest entwickeln; die Bestandsprüfung nicht deaktivieren. Die Maximal-zwei-Regel mit Tests für 3-/4-fache Dubletten, echte Regionalvarianten, vorhandene Receiver-IDs und unveränderte fremde Produktbytes absichern.

## 5. Freigabe und Nachweis
- Nur bei vollständig grünen eigenen und relevanten gemeinsamen Prüfungen, aktuellem Review ohne offene relevante Befunde, mergefähigem exaktem PR-Head, bestandener Bestandserhaltung und Archiv-/Artefaktprüfung mergen. Kein fremder Datenfehler als künstliche Voraussetzung.
- Produktion nach Merge überprüfen: tatsächlich öffentlich ausgelieferte XMLTV-Datei laden, gzip/XML-Integrität, Manifest-Hash, Receiver-IDs, echte zeitnahe Programme und geprüfte Logos nachweisen. Erst danach Abschluss und TiviMate-Aktualisierung melden.
- Nur echte Fortschritte und neue Blocker melden, mit konkreter Ursache und nächster Reparatur. Kein Status-Pingpong ohne Fortschritt. Bestehende Freigabewächter weiterverwenden statt neue parallele Wächter zu erzeugen.
