# UnityTranslator – Benutzerhandbuch

## Arbeitsbereich

Die Seitenleiste gruppiert Vorbereitung, Übersetzung/Prüfung und Ausgabe. Ziehen Sie die Trennlinien, um Liste und beschriftete Quell-/Zieltexteditoren anzupassen. Unten wechseln Sie zwischen **Textvergleich** und **Referenzen und Prüfungen**; Prüfhinweise bleiben sichtbar. **Datensatzaktionen** enthält Verlauf, neue Kandidaten, Pluralbearbeitung und Entwurfsentfernung. **Massenaktionen** enthält Seiten-/Filter-/Projektaktionen mit den bisherigen Vorschauen und Bestätigungen. Speichern und menschliche Freigabe bleiben getrennt. Formulare sind in kleinen Fenstern scrollbar (mindestens 900 × 740).

## Verifizierter Dialogkontext

Die Pilotvorbereitung zeigt die Eintrags-/Kontextphase vor Modellanfragen. Große Projekte benötigen anfangs einen Kontextdurchlauf. Abbrechen beendet die Vorbereitung sicher; Schließen wartet auf sichere Bereinigung. Setzen Sie einen gespeicherten Pilotauftrag mit Fortsetzen fort, statt das Projekt neu anzulegen.

In den erweiterten Modelleinstellungen ist **Verifizierte benachbarte Dialogzeilen verwenden** optional und standardmäßig aus. Unterstützte Ren’Py-Abschnitte zeigen die Quellreihenfolge und liefern bis zu zwei Quellzeilen davor und danach. Auswahl, Bedingungen, Sprünge, Aufrufe, unbekannte Syntax und Dateigrenzen unterbrechen das Fenster; Vorlagen verknüpfen nur Zeilen desselben Blocks. Unity-Begriffstabellen und Quellen ohne belegte Reihenfolge bleiben einzeln. Die Prüfung zeigt Referenzen, die bei knappem Anfragebudget reduziert werden. Ein Moduswechsel erfordert einen passenden geprüften Pilotlauf. Bestehende Aufträge, Übersetzungen, Entwürfe und Freigaben bleiben erhalten; natürlichere Übersetzungen sind nicht garantiert.

## Installation und Sprache

Entpacken Sie unter Windows x64 das **gesamte** Anwendungs-ZIP in einen eigenen Ordner
und starten Sie `UnityTranslator.exe`. Das fertige Paket benötigt kein Python.
Start aus dem Quellcode:

```powershell
uv sync --locked --extra ui
uv run --extra ui unitytranslator gui
```

Die Standardsprache ist Englisch. Unter **Language** neben **Help** stehen acht Sprachen
zur Auswahl. Die Änderung gilt nach dem nächsten Programmstart und ändert nicht die
Quell- oder Zielsprache des Projekts.

## Übersetzen

1. **Projekt:** Wählen Sie den Spielordner und einen separaten Projektordner sowie die
   Sprachcodes. Öffnen Sie vorhandene Projekte, um Ihre Arbeit fortzusetzen.
2. **Texte:** Prüfen Sie die Kompatibilität, wählen Sie eine unterstützte Quelle und
   extrahieren Sie die Texte. Lese- und Installationsunterstützung werden getrennt geprüft.
3. **Modell:** Starten Sie LM Studio oder llama-server und laden Sie selbst ein Modell.
   Tragen Sie die lokale Adresse und Modell-ID ein und testen Sie die Verbindung.
   Der Test zeigt die vergangene Zeit und die Antwortgeschwindigkeit und lässt sich
   abbrechen.
4. **Glossar:** Ergänzen Sie bei Bedarf geschützte Namen, Fachbegriffe und Stilregeln.
5. **Übersetzen:** Führen Sie zuerst einen repräsentativen Pilotlauf durch und prüfen
   Sie ihn, bevor Sie den Gesamtauftrag starten. Wählen Sie 1–36 parallele Anfragen
   passend zum Server. Minimieren stoppt den Auftrag nicht. Pause wartet auf laufende
   Anfragen; Abbrechen beendet die Client-Aufgaben.
   Schließen oder ein anderes Projekt öffnen pausiert einen laufenden Auftrag; setzen Sie
   ihn ausdrücklich fort. Bleibt der Modellserver unerreichbar, pausiert der Auftrag,
   ohne Versuche der Einträge zu verbrauchen.
   Platzhalter wie `%d`, `%s` oder `%(name)s` in Ren'Py-Oberflächentexten und gepaarte
   eigene Text-Tags wie `{shake}…{/shake}` müssen unverändert erhalten bleiben; ältere
   Projekte aktivieren diese Prüfungen durch erneutes Extrahieren mit
   `--format-rules renpy-text-v3`.
   Auch selbstschließende eigene Tags, die das Spiel registriert, wie `{energy=-5}`,
   müssen unverändert bleiben. Neue Projekte prüfen sie; ältere Projekte aktivieren
   dies mit `--format-rules renpy-text-v4` oder unter **Texte** mit
   **Ren'Py-Textregeln bei dieser Extraktion auf renpy-text-v4 aktualisieren**.
   Gibt es unfertige Übersetzungsaufträge, listet das Programm sie auf und bricht sie
   erst nach Ihrer Zustimmung ab, zusammen mit der gespeicherten Extraktion. Während der
   Extraktion zeigt **Texte** den aktuellen Schritt (Lesen, Überprüfen, Vergleichen,
   Schreiben) und seinen Fortschritt.
   Nach dieser Aktualisierung braucht ein Batch-Job einen neuen geprüften Piloten.
6. **Prüfen:** Vergleichen und bearbeiten Sie Texte, speichern Sie und genehmigen Sie
   anschließend. Ein gespeicherter Entwurf ist keine Genehmigung. Die Seitengenehmigung
   gilt nur für ausgewählte geeignete Einträge. Bei der Genehmigung aller Übersetzungen
   bestätigen Sie erst Umfang und Warnungen und geben dann den angezeigten Satz genau
   ein. Bis zur letzten Schaltfläche können Sie abbrechen. Entwürfe und Formatfehler
   bleiben ausgenommen; bei Änderungen an der Vorschau wird nichts teilweise genehmigt.

Neue Ren'Py-Extraktionen lesen auch Sprecher, die als `mc.name "…"`, `girls[0] "…"` oder `e"…"` geschrieben sind, sowie `call … from`- oder `label`-Zeilen mit zusätzlichen Leerzeichen. Bestehende Projekte behalten ihre bisherige Einlesung bei, bis Sie erneut extrahieren; bestehende Datensatz-Identitäten, Übersetzungen und Genehmigungen bleiben erhalten.

**Glossar** > **Feste Steuermarkierungen** schützen Literale, die der Spielcode im angezeigten Text prüft, wie etwa eine Menüauswahl, die auf ` (disabled)` endet. **Kandidaten in verifizierten Quellen finden** listet diese mit Code-Nachweisen auf, ohne das Spiel auszuführen; prüfen Sie jede Zeile und speichern Sie anschließend. Das Modell kann eine gespeicherte Steuermarkierung nicht ändern, verschieben, entfernen oder hinzufügen, und solche Übersetzungen können weder genehmigt noch exportiert werden. Das Speichern von Markierungen erfordert einen neuen überprüften Pilotlauf.

**Glossar** > **Reine Darstellungs-Tags** listet die benutzerdefinierten Ren'Py-Text-Tags eines Spiels auf, die lediglich Text färben oder die Größe ändern, wie zum Beispiel eine rote Bedingungslinie unter einer Menüauswahl. Andere benutzerdefinierte Tags fügen einen Überprüfungshinweis hinzu, da ein Tag die umschlossenen Wörter verändern kann. **Benutzerdefinierte Tags in Quellen finden** zählt die benutzerdefinierten Tags in den Datensätzen des Projekts, ohne das Spiel auszuführen; behalten Sie nur Tags, die niemals die Wörter verändern, und speichern Sie diese dann. Gespeicherte Tags bleiben geschützt und geprüft; lediglich ihr Überprüfungshinweis wird bei neuen Übersetzungen nicht mehr angezeigt.

Unter **Glossar** > **Terminologie** beschränkt **Gilt für** einen Begriff auf alle Texte, auf **Oberfläche und Menüs**, auf **Oberflächenbeschriftungen (ganzer Text)** (der ganze sichtbare Text muss der Begriff sein, sodass Save zu einer Save-Schaltfläche passt, aber nicht zur Auswahl Save money) oder auf **Dialog und Erzählung**. Ein Begriff außerhalb seines Bereichs wird weder an das Modell gesendet noch als fehlender Glossarbegriff gemeldet. **Vorlage anwenden…** bietet ein Startglossar und einen Startstil für das Sprachpaar des Projekts an, etwa **Türkischer Visual Novel für Erwachsene** für Englisch nach Türkisch. Die Vorschau listet die hinzuzufügenden Begriffe, Konflikte mit Ihren Einträgen (Ihre bleiben immer erhalten) und die Stiltexte auf und zählt die Datensätze, die als betroffen markiert werden. Sie zeigt außerdem, wie viel Platz jeder Stiltext in einer Anfrage mit den Einstellungen Ihres letzten Auftrags lässt, und warnt, wenn lange Datensätze fehlschlagen könnten. Beim Anwenden entstehen neue Glossar- und Stilversionen, die Sie wie jede andere bearbeiten können; **Vorheriges Glossar/vorherigen Stil wiederherstellen** wählt die Versionen vor der letzten Anwendung wieder aus und listet die Änderungen auf; das Speichern oder Wiederherstellen eines anderen Glossars oder Stils beendet dieses Angebot. Ein Glossar mit eingeschränkten Begriffen benötigt diese oder eine neuere Version.

Wenn ausstehende Datensätze den Text des jeweils anderen wiederholen, kann **Massenübersetzung starten** pro Wiederholungsgruppe einen Datensatz an das Modell senden. Wenn jeder in der Warteschlange befindliche Datensatz fertiggestellt wurde, erhalten die übrigen dessen warnungsfreie Übersetzung als ungenehmigten Übersetzungsspeicher-Kandidaten; ein abgebrochener Auftrag bietet nichts an. **Übersetzungsspeicher wiederverwenden** kann zudem identische Ren'Py-Zeilen über Anweisungen hinweg anhand des Sprechers zuordnen. Geschwindigkeit und Restzeit beruhen auf der tatsächlich verstrichenen Zeit.

## Sichern, installieren und teilen

Exportieren Sie JSON oder eine Projektsicherung. Schließen Sie das Spiel vor der
Installation. Lassen Sie unter „Auf Spiel anwenden“ einen Plan erstellen, prüfen Sie
die neuen Dateien und bestätigen Sie separat. Starten Sie das Spiel selbst und prüfen
Sie Zeichen, Layout und Bedeutung. Die Spielintegration ist experimentell.

Entfernen Sie Ergänzungen über das ursprüngliche Projekt. Überschreiben oder löschen
Sie `winhttp.dll`/`doorstop_config.ini` nicht blind und setzen Sie das Originalinventar
nicht zurück. Siehe [Entwicklerhilfe](../docs/installation.md).

Empfänger eines freigegebenen Übersetzungs-ZIPs wählen über `Kur.cmd` den passenden
Spielordner. `Kaldir.cmd` entfernt nur unveränderte eigene Ergänzungen. Modell und
UnityTranslator werden beim Empfänger nicht benötigt. Lizenz- und Quellmaterialien
müssen erhalten bleiben. Nicht jedes Unity-Spiel wird unterstützt; automatische Prüfungen
garantieren keine Übersetzungsqualität. Technische Diagnosen können im Original bleiben.


Quell- und Zielsprache der Spielübersetzung sind unabhängig von der Oberflächensprache. Verwenden Sie ja für Japanisch, it für Italienisch oder pt-BR für brasilianisches Portugiesisch; andere Sprachcodes können eingegeben werden. Die Quellsprache muss im Spiel vorhanden sein. Fehlende oder mehrdeutige Spalten werden abgelehnt. Das Modell muss das Sprachpaar unterstützen. Bestehende Projektsprachen, Freigaben und eigene Stilregeln bleiben erhalten; prüfen Sie ältere sprachspezifische Regeln. Prüfen Sie Schriftarten, RTL-Layout und Pluralformen mit einem kleinen Patch vor der Weitergabe. Englisch kann auch Zielsprache sein.

## Krypta FM

Für den passenden Krypta-FM-Build `en` als Quelle und `tr` als Ziel wählen. Profil 2 umfasst 449 Felder aus 34 TextAssets und einem Tagebuchraster; zwei Quellen und weitere UI-/Bildtexte bleiben ausgeschlossen. IDs und Freigaben bleiben erhalten.

Nach Prüfung und Freigabe das Spiel schließen und unter „Auf Spiel anwenden“ den Plan für die zwei neuen Dateien `winhttp.dll` und `doorstop_config.ini` prüfen. Die experimentelle Laufzeit bleibt im separaten Projekt; Originaldateien werden nicht ersetzt. Zusätze über dasselbe Projekt entfernen. Textexporte sind keine Installationspakete; teilbare Installations-ZIPs unterstützen auch den passenden Krypta-Build en→tr. Empfänger starten Install.cmd, prüfen den Dateiplan und geben INSTALL ein; Uninstall.cmd entfernt nur unveränderte eigene Zusätze. Die portable Kombination wurde synthetisch geprüft; eine eigene Prüfung im Spiel steht aus. Start/Menü, Optionen, Übergang ins Spiel, Pause und Untertitel wurden beobachtet. Andere Ansichten, Sprachwechsel und Textlayout müssen manuell geprüft werden; eine lange Optionsbeschriftung kann ihren Hilfetext überlagern.

In den erweiterten Modelleinstellungen steuert der „Modell-Denkmodus“ den Denkprozess des Modells. Der „Serverstandardwert“ behält das Verhalten des Servers bei. „Adaptives Budget (llama.cpp)“ lässt das Modell proportional zu jedem Datensatz denken: Kurzer Oberflächentext erhält ein kleines Denkbudget, während langer Text und verifizierter benachbarter Dialog mehr erhalten. Dies kann Aufgaben viel schneller machen, ohne den Denkmodus auf „Aus“ zu stellen. „Aus“ deaktiviert das Denken für LM Studio und llama.cpp und kann die Qualität bei kontextabhängigem Text verringern. Die Unterstützung hängt vom geladenen Modell und Server ab; eine nicht unterstützte Option kann den Vorgang stoppen. Der Pilotbericht zeigt, wie viel das Modell nachgedacht hat. Das Ändern dieser Einstellung erfordert einen passenden, überprüften Piloten.

## Ren'Py-Übersetzung

Wählen Sie unter Texte die Engine und scannen Sie das Spiel. Eine Datei unter
`game/tl/<Sprache>/*.rpy` liest den gesamten Sprachordner. Ursprüngliche `.rpy`,
verifizierte `_ren.py` und RPA-3.0-Archive mit Quellen werden anhand geprüfter
Quellverträge aus Ren'Py 8.1.2 und 8.3.6 kontrolliert. Die Versionsnummer allein
gewährt keine Unterstützung. Große Mengen und überschneidungsfreie lose Dateien
und Archive werden unterstützt; gleiche Pfade oder Quellbasisnamen werden abgelehnt.
Abgedeckt sind einzeilige Dialoge mit Charakter- und temporären `@`-Attributen,
`nointeract`, ausdrückliche `_()`-Schlüssel und Menütexte. Menüsätze müssen vor den
Auswahlmöglichkeiten stehen und dürfen nicht mit Überschriften gemischt werden.
Voice/nvl-Gruppen, mehrzeilige Dialoge, dynamischer Text, rein kompilierte Eingaben
und Bildbeschriftungen bleiben ausgeschlossen. Beachten Sie die gemeldeten Lücken.
Spielcode wird nicht ausgeführt. Große Exporte können nummerierte Dateien enthalten;
bewahren Sie den vollständigen Export zusammen auf.

Installations-ZIPs benötigen Ren'Py `8.1.2.23090503` (Format 3) oder eine passende Laufzeitfamilie (Format 4, siehe unten); private Repository-, KI-Werkzeug- oder Zugangsdaten verhindern die Kopierpaketierung.

Verwenden Sie die vorhandene Modell-, Pilot-, Entwurfs- und Freigabeprüfung.
Vorlagentexte bleiben im Verlauf schreibgeschützt und werden nicht automatisch
freigegeben. Geben Sie nach menschlicher Freigabe eine Ren'Py-Zielkennung wie
`turkish` ein; Sprachcodes werden nicht automatisch zugeordnet. Entwürfe zuerst
abschließen oder verwerfen. Native Dateien werden nur im Projekt vorbereitet;
widersprüchliche freigegebene globale Schlüssel verhindern den Export.

**Ren'Py-Installations-ZIP erstellen** verpackt freigegebene Übersetzungen für den passenden Build mit einer Spiel-EXE im Hauptordner. ZIP außerhalb des Spiels entpacken, `Install.cmd` starten, den Originalspielordner einmal wählen, Dateiplan prüfen und `INSTALL` eingeben. Das Spiel wird nicht kopiert; vorhandene Dateien werden nicht überschrieben. Konflikte stoppen die Installation. Nur Übersetzungen, `Play-Translated.cmd` und kleine Eigentumsbelege werden hinzugefügt; Originaldateien brauchen kein Backup.

Andere Builds als 8.1.2 erhalten nur dann ein Format-4-ZIP, wenn ihre Ren'Py-Engine zu einer mitgelieferten Laufzeitfamilie passt; die Exportseite nennt die Familie und ihren Nachweisstatus, bevor das ZIP erstellt wird. Die aktuellen Familien haben nur statische Nachweise, daher ist die Installation ein Pilot auf einer vollständigen Kopie des Spielordners: zuerst mit `Install.cmd -GameFolder "<Kopie>" -ReviewOnly` prüfen (es wird nichts geschrieben und keine Ordnerauswahl geöffnet), dann `Install-Pilot.cmd` starten, die Kopie wählen und `PILOT` eingeben. Das Originalspiel unverändert lassen. Wenn ihre Engine-Prüfungen passen und kein Spielskript mit ihr in Konflikt steht oder eine eigene Standard- oder feste Sprache festlegt, fügt das ZIP auch eine kleine feste Sprachauswahl hinzu: Im Spiel wechselt Alt+L zwischen der ursprünglichen, unübersetzten Skriptsprache und der Übersetzung (nicht zu einer anderen mitgelieferten Übersetzung), und Ren'Py merkt sich die Wahl für normale Starts. Alt+L beruht nur auf dem Engine-Quellcode und wurde noch nicht in einem laufenden Spiel getestet. `Play-Translated.cmd` wählt die Übersetzung erneut, sobald Ren'Py das Spiel neu startet (Start, Rückkehr zum Hauptmenü, Spielende), nach jedem Laden und bei einer Wiederholung; einen Starter für die Originalsprache gibt es nicht. Vor `Remove.cmd` mit Alt+L zurückwechseln und das Spiel schließen. `Remove.cmd -GameFolder "<Kopie>" -ReviewOnly` zeigt den Entfernungsplan, ohne zu schreiben; nur die `.rpyc`-Dateien löschen, die er unter `unowned_compiled_sidecars` nennt, einschließlich `game/unitytranslator_language_selector.rpyc`. Solange geänderte oder unbekannte Dateien im Übersetzungsordner bleiben, behält die Entfernung die Sprachauswahl, damit Alt+L weiter funktioniert; danach `Remove.cmd` erneut ausführen. Meldet die Exportseite, dass keine Sprachauswahl hinzugefügt wurde, behalten normale Starts dieser Kopie die Übersetzung, bis `Remove.cmd` den Patch entfernt; meldet sie, dass das Spiel eine feste Sprache festlegt, können normale Starts stattdessen die Sprache des Spiels verwenden, und `Play-Translated.cmd` wählt weiterhin die Übersetzung. Andere Builds werden mit Begründung abgelehnt.

`Play-Translated.cmd` im Spielordner wählt die Übersetzung. Normale Spielstände bleiben nutzbar; Spielen kann Spielstände, Caches, Logs und Bytecode verändern. Entfernen stellt keinen früheren Spielstand wieder her.

ZIP für `Remove.cmd` behalten. Spiel schließen und denselben Ordner wählen. Nur unveränderte belegte Zusätze werden entfernt; geänderte, verknüpfte oder unbekannte Dateien und Belege bleiben. Bei erzeugten `.rpyc` der Übersetzung oder der Sprachauswahl stoppt die Entfernung vor jedem Löschen und nennt sie: nur diese Dateien manuell prüfen/entfernen, dann erneut versuchen. Keine anderen Spiel-`.rpyc` löschen. Alte ZIPs behalten ihr vollständiges Kopierverfahren.

Nach einem Spiel- oder AIO-Update passt ein vorhandenes ZIP nicht mehr: mit Alt+L zurückwechseln, falls das ZIP es hinzugefügt hat, und das Spiel schließen, den alten Patch mit seinem eigenen `Remove.cmd` entfernen, das Spiel aktualisieren, erneut extrahieren und prüfen, dann ein neues ZIP exportieren und installieren; die Empfängerprüfungen lehnen ein geändertes Spiel ab (Format 4 vergleicht die im ZIP gebundenen Hashes der Spieleingaben, Format 3 das Build-Inventar).

Wenn Sie nach einem Update erneut extrahieren und zuvor gelesene Skriptdateien fehlen oder nicht lesbar sind, speichert das Programm nichts, listet sie auf und fragt nach. Die Frage zählt alle Einträge, die die aktive Liste verlassen würden, auch Zeilen in anderen Dateien, die sich nicht mehr sicher zuordnen lassen; ihre Übersetzungen bleiben im Projekt und kehren zurück, sobald der Text wieder lesbar ist. Ein geprüfter Pilot bleibt gültig, solange höchstens 5 % der Einträge neu oder geändert sind; der Hinweis zum Batch-Job nennt die Anzahl. Ein vor dem Update vorbereiteter Auftrag mit verifiziertem Nachbardialog kann nicht fortgesetzt werden: Brechen Sie ihn ab und starten Sie einen neuen Batch-Job; fertige Übersetzungen bleiben erhalten. Andere Aufträge lassen sich fortsetzen und überspringen Einträge, deren Quelle sich geändert hat. Fehlt die Datei oder das Archiv, an das das Projekt zuerst gebunden wurde (bei der ersten Extraktion das erste nach Namen), wird die Extraktion abgelehnt, bis es wieder vorhanden ist.

CLI: `export-renpy-zip --game ... --project ... --language turkish`.

Auf der Exportseite listet **Spielschriftarten prüfen** die Zeichen aktueller Übersetzungen und die üblichen Buchstaben der Zielsprache, die den Schriftdateien im Spielordner und in seinen Archiven fehlen, sowie die Skriptzeilen, in denen diese Dateien genannt werden; es liest nur Dateien und kann nicht erkennen, welche Schriftarten das Spiel verwendet. Das Ersetzen von Schriftarten wird noch nicht unterstützt; Schriftarten, Layout und weitere Spielszenen im Spiel prüfen.

Zeigt der Pilotbericht einen laufenden Auftrag, aktualisieren Sie ihn nach dessen Ende. Ein abgebrochener Pilot kann bewertet werden, wenn die gesamte erforderliche Stichprobe versucht wurde und Ergebnisse vorliegen. Dies ermöglicht den Gesamtauftrag bei gleichen Einstellungen und Quellen, gibt aber keine Übersetzungen frei.

Nach der Pilotbewertung gelten gespeicherte Glossar-/Stiländerungen ohne neuen Pilotlauf für neue Anfragen. Laufende Anfragen verwenden ihre ursprünglichen Regeln; vorhandene Übersetzungen bleiben unverändert. Prüfen Sie betroffene Einträge und übersetzen Sie sie bei Bedarf ausdrücklich neu. Geprüfte Piloteinstellungen verwenden stellt Modell-/Generierungswerte wieder her und behält das aktuelle Glossar und den aktuellen Stil.

In der Prüfung sendet Einträge dieser Seite erneut übersetzen bis zu 200 Einträge der sichtbaren gefilterten Seite mit aktuellen Modelleinstellungen und gespeichertem Glossar/Stil an die gemeinsame Warteschlange. Ein passender geprüfter Pilotlauf ist erforderlich. Entwürfe und laufende Einträge sind ausgeschlossen. Freigegebener Text bleibt ausgewählt; neue Kandidaten erscheinen im Verlauf. Der Übersetzungsreiter zeigt den Fortschritt.

Unter Prüfung kann **Sammelaktionen** nichtleere, exakt mit der Quelle identische Übersetzungen freigeben oder leere Übersetzungen auf Ausstehend setzen. Beide Aktionen umfassen alle Seiten der aktuellen Filter; Anzahl und Beispiele erscheinen vor der Bestätigung. Für das ganze Projekt Filter löschen. Entwürfe, wartende/laufende Einträge und bestehende Freigaben sind ausgeschlossen. Quelltextkopien können unübersetzte Sätze sein; die Freigabe ist Ihre ausdrückliche Entscheidung. Leere Einträge behalten ihren Verlauf; es werden keine Modellanfragen gesendet. Starten Sie danach unter Übersetzen einen Sammelauftrag mit der üblichen Pilotprüfung.

Beim Zurücksetzen leerer Übersetzungen auf Ausstehend sind Warteschlangeneinträge pausierter Aufträge zulässig. Die Vorschau zeigt ihre Anzahl; beim Fortsetzen werden die alten Einträge wegen der geänderten Arbeitsversion übersprungen. Auftrags- und Versuchsverlauf bleiben erhalten. Andere wartende/laufende Einträge blockieren die Aktion weiterhin; ausgeschlossene Treffer werden getrennt von fehlenden Treffern gemeldet.

**Sammelaktionen** > **Übersetzungsspeicher wiederverwenden** bietet die genehmigte Übersetzung eines Datensatzes für andere Datensätze mit exakt demselben Quelltext, denselben Textregeln, derselben Kategorie, demselben Kontext und denselben Dialog-Nachbarn an. Es deckt das gesamte Projekt ab, nicht nur die gefilterten Seiten. Optional werden auch warnungsfreie, nicht genehmigte Modellübersetzungen wiederverwendet, die mit den aktuellen Modelleinstellungen und dem Glossar/Stil erstellt wurden, und es werden reine Historien-Kandidaten zu Datensätzen hinzugefügt, die bereits eine nicht genehmigte Übersetzung haben. Die Vorschau zählt neue Kandidaten, Konflikte (Quellen mit unterschiedlichen Übersetzungen; für sie wird nichts wiederverwendet) und übersprungene Datensätze auf, bevor Sie bestätigen. Kandidaten werden niemals genehmigt und ersetzen niemals eine Genehmigung, einen Entwurf oder eine aktuelle Übersetzung; Überprüfung und Historie kennzeichnen sie als **Übersetzungsspeicher** mit ihrem Quelldatensatz. Gleicher Quelltext kann eine andere Übersetzung benötigen, daher überprüfen Sie bitte jeden einzelnen.

**Sammelaktionen** > **Lokalen Reviewer ausführen** ist optional und wird nur ausgeführt, wenn Sie es bestätigen. Starten Sie zuerst Ihren lokalen Server und laden Sie das Modell selbst; die App startet oder lädt niemals eines herunter und stoppt mit einer Meldung, wenn der Server nicht erreicht werden kann. Es sendet jede aktuelle Übersetzung, die den Filtern entspricht und mit denselben Einstellungen noch nicht geprüft wurde, in Teilen von 500 an das unter **Modell** ausgewählte Modell, welches lediglich Fehlercodes (Bedeutung, Auslassung, Hinzufügung, Terminologie, Tonfall, Grammatik) und eine kurze Notiz hinzufügen kann. Prüfung und Verlauf zeigen diese als **Lokaler Reviewer** mit dem Modell an, das sie erstellt hat. Sie ändern niemals Text, Status, Prüfungen oder Freigaben und bleiben beim geprüften Text bestehen: Nach einer Bearbeitung gelten sie nicht mehr. **Lokale Überprüfung pausieren** wartet auf die aktiven Anfragen; **Lokale Überprüfung fortsetzen** setzt dieselben Datensätze mit demselben Modell fort. **Lokale Überprüfung abbrechen**, das Schließen des Projekts oder der App sowie ein Serverstopp behalten abgeschlossene Prüfungen bei; ein erneutes Ausführen mit denselben Filtern und Einstellungen setzt dort fort, wo es aufgehört hat. Während die Prüfung läuft, warten Übersetzungsaufträge und andere Modellanfragen; pausieren Sie sie, um diese auszuführen. Modellvorschläge können falsch sein; Ihre Prüfung entscheidet.

Review-Filter können die Liste zudem nach Dateipfad-Präfix, Datensatzschlüssel-Präfix (z. B. `dialogue/start`), exaktem Sprecher (`narrator` für Narration), Übersetzungsursprung und lokalem Reviewer-Ergebnis eingrenzen. **Sammelaktionen** > **Gefilterte Übersetzungen genehmigen** genehmigt die aktuellen Übersetzungen jedes Datensatzes, der diesen Filtern entspricht, auf allen Seiten. Datensätze mit dem Status „Prüfung erforderlich“ und Datensätze mit Codes des lokalen Reviewers werden ausgeschlossen, sofern Sie diese nicht im ersten Dialog einschließen; Entwürfe, in Warteschlange stehende Datensätze, Format- oder Steuermarkierungsprobleme sowie bereits genehmigte Übersetzungen werden immer ausgeschlossen. Die Vorschau zeigt die Filter, Anzahlen, Ausschlussgründe und Beispiele an; bestätigen Sie, dass Sie sie geprüft haben, und geben Sie dann die angezeigte Phrase ein. Wenn sich die Auswahl vor der Bestätigung ändert, wird nichts genehmigt und Sie öffnen die Vorschau erneut. Das Projekt protokolliert, welche Übersetzungen jede dieser Genehmigungen abgedeckt hat. Es gibt kein massenweises Rückgängigmachen, prüfen Sie daher zuerst die Filter und Beispiele.
