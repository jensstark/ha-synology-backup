# Synology Backup für Home Assistant

[English](README.md)

Nur lesende Überwachung von **Hyper-Backup**-Aufgaben und **Snapshots** auf
Synology-NAS (DSM 7) in Home Assistant. Gebaut für die Frage „Hat das Backup
heute Nacht geklappt?“: je Backup-Aufgabe ein Problem-Sensor, der angeht, wenn
der letzte Lauf fehlschlug, zu lange kein erfolgreicher Lauf war, das Ziel
offline ist oder die Aufgabe verschwunden ist.

Die Integration startet, stoppt oder ändert nichts auf der NAS. Sie ruft nur
`list`-, `status`-, `get`- und `getinfo`-Methoden der DSM-Web-API auf.

## Voraussetzungen

- Home Assistant 2026.10 oder neuer (die Integration importiert `BinarySensorDeviceClass` aus
  `homeassistant.components.binary_sensor.const`, das es in 2026.9 noch nicht gibt)
- Synology-NAS mit DSM 7 (getestet mit DSM 7.4.1 auf DS923+ und DS124)
- Ein **eigener DSM-Benutzer** für diese Integration (nicht der der Integration
  Synology DSM), ohne Zwei-Faktor-Anmeldung.
  Die Hyper-Backup-API antwortet nur Mitgliedern der Gruppe
  **administrators**. Schränke den Benutzer so weit ein, wie DSM es erlaubt:
  - Systemsteuerung → Anwendungsberechtigungen: alles außer **DSM** verweigern;
    DSM auf die IP-Adresse von Home Assistant beschränken.
  - Freigegebene Ordner: kein Zugriff.
  - Ein langes Passwort, das sonst nirgends verwendet wird.

## Installation

### Marketplace (HACS)

1. **Einstellungen → Marketplace → ⋮ → Aus Link hinzufügen**:
   `https://github.com/jensstark/ha-synology-backup`, Typ **Integration**.
2. *Synology Backup* installieren und Home Assistant neu starten.

### Von Hand

`custom_components/synology_backup` nach `/config/custom_components/` kopieren
und Home Assistant neu starten.

## Einrichtung

**Einstellungen → Geräte & Dienste → Integration hinzufügen → Synology Backup**, je NAS einmal:

| Feld | Bedeutung |
|---|---|
| Host | Name oder IP-Adresse der NAS |
| Port | HTTPS-Port von DSM, Standard 5001 |
| SSL-Zertifikat prüfen | Standardmäßig an; braucht ein zum Hostnamen passendes Zertifikat |
| Benutzername / Passwort | Der eigene DSM-Benutzer |

Die Seriennummer der NAS kennzeichnet den Eintrag; dieselbe NAS lässt sich
nicht doppelt hinzufügen.

### Optionen

| Option | Standard | Bedeutung |
|---|---|---|
| Abfrageintervall | 15 min | Wie oft die NAS gefragt wird |
| Problem, wenn kein erfolgreiches Backup seit | 26 h | Schwelle des Problem-Sensors |
| Sensoren für Aufgabenplaner-Einträge | aus | Nächster Lauf benutzerdefinierter Aufgaben |

## Entitäten

### Je Hyper-Backup-Aufgabe (ein Gerät je Aufgabe)

| Entität | Typ | Inhalt |
|---|---|---|
| Letzter Lauf | Zeitstempel | Ende des letzten Laufs |
| Letzter Erfolg | Zeitstempel | Ende des letzten erfolgreichen Laufs |
| Letztes Ergebnis | Enum | `done`, `failed`, `partial`, `cancel`, `suspend`, `none`, `other`; Attribut `raw_result` |
| Nächster Lauf | Zeitstempel | Nächster geplanter Lauf |
| Status | Enum | `waiting` / `running`; Attribute `raw_status`, `progress` |
| Zielgröße | Datengröße | Belegter Platz des Backups am Ziel |
| Problem | binär (Problem) | An, wenn einer der Gründe unten zutrifft; Attribut `reasons` |

Gründe: `last_result_not_done`, `no_recent_success`, `never_successful`,
`target_offline`, `task_missing`.

Verschwindet eine Aufgabe aus Hyper Backup, bleibt ihr Gerät erhalten; die
Sensoren werden unverfügbar und der Problem-Sensor geht an (`task_missing`).
Ist das gewollt, das Gerät in der Oberfläche löschen.

### Je NAS

- **Snapshots *Freigabe*** und **Neuester Snapshot *Freigabe*** für jede
  Freigabe mit mindestens einem Snapshot.
- Mit eingeschalteter Option: **Nächster Lauf *Aufgabe*** für jede
  benutzerdefinierte Aufgabe des Aufgabenplaners. Letzten Lauf und Ergebnis
  bietet die DSM-API dafür nicht.

## Beispiel-Automation

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.backup_nas_problem
    to: "on"
actions:
  - action: notify.notify
    data:
      message: >
        Backup-Problem: {{ state_attr('binary_sensor.backup_nas_problem', 'reasons') | join(', ') }}
```

## Bekannte Einschränkungen

- Andere Ergebnisse als `done` und laufende Zustände sind auf einem echten
  System noch nicht beobachtet; unbekannte Werte erscheinen als `other`, der
  Rohwert steht im Attribut.
- DSM meldet die Zielgröße in KiB.
- Kein letzter Lauf und kein Ergebnis für Aufgabenplaner-Einträge (bietet die
  API nicht).
- Hyper Backup Vault (die empfangende Seite) wird nicht überwacht.

## Fehlersuche

- **Anmeldung abgelehnt, obwohl das Passwort stimmt:** Der Benutzer darf DSM
  nicht verwenden (Anwendungsberechtigungen), oder das Konto nutzt 2FA.
- **IP gesperrt:** DSM sperrt eine Adresse nach wiederholten Fehlversuchen
  (Systemsteuerung → Sicherheit → Schutz → Zulassen/Blockieren-Liste).
- **Diagnose:** Integration → ⋮ → Diagnosedaten herunterladen. Zugangsdaten,
  Host und Seriennummer sind geschwärzt.

## Entfernen

Einstellungen → Geräte & Dienste → Synology Backup → ⋮ → Löschen, danach die
Integration im Marketplace entfernen (oder den Ordner löschen) und den
DSM-Benutzer löschen.

## Lizenz

MIT
