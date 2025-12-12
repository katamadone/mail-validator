import imaplib
import email
import email.header
import email.utils
from datetime import datetime, timedelta, time 
import yaml
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
import sys 
import locale
import logging
import os
import re 

# --- Globale Locale-Einstellung für Umlaute ---
try:
    locale.setlocale(locale.LC_ALL, 'C.UTF-8')
except locale.Error:
    pass

# --- 1. Logging Setup ---
def setup_logging(config):
    """Konfiguriert das Logging-Modul und erstellt das Log-Verzeichnis."""
    LOG_DIR = 'log'
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR)

    logger = logging.getLogger('MailMonitor')
    logger.setLevel(logging.DEBUG) 

    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # Konsolen-Handler (immer INFO)
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(formatter)
    logger.addHandler(ch)

    # Datei-Handler (optional, DEBUG)
    if config.get('debug_logging', False):
        log_file_name = config.get('log_file', 'mail_monitor.log')
        log_file_path = os.path.join(LOG_DIR, log_file_name)
        
        fh = logging.FileHandler(log_file_path, mode='w', encoding='utf-8')
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(formatter)
        logger.addHandler(fh)
        logger.info(f"Debug-Logging in Datei '{log_file_path}' aktiviert.")
        
        return logger, log_file_path
        
    return logger, os.path.join(LOG_DIR, config.get('log_file', 'mail_monitor.log'))

# --- 2. Konfiguration laden ---
def load_config(config_file='config.yaml'):
    """Lädt die Konfiguration aus einer YAML-Datei."""
    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        print(f"FATAL: Konfigurationsdatei '{config_file}' nicht gefunden.")
        sys.exit(1)
    except yaml.YAMLError as e:
        print(f"FATAL: Fehler beim Parsen der Konfigurationsdatei: {e}")
        sys.exit(1)

# --- 3. E-Mail-Versand (HTML & Anhang) ---
def send_notification_email(config, subject, body_html, log_file_path):
    """Sendet eine HTML-E-Mail-Benachrichtigung, optional mit Log-Anhang."""
    
    msg = email.mime.multipart.MIMEMultipart()
    msg['Subject'] = subject
    msg['From'] = config['notification_email_from']
    msg['To'] = config['notification_email_to']

    msg.attach(email.mime.text.MIMEText(body_html, 'html', 'utf-8'))

    if config.get('attach_log', False) and os.path.exists(log_file_path):
        try:
            with open(log_file_path, 'rb') as attachment:
                part = email.mime.base.MIMEBase('application', 'octet-stream')
                part.set_payload(attachment.read())
            encoders.encode_base64(part)
            part.add_header(
                'Content-Disposition',
                f"attachment; filename= {os.path.basename(log_file_path)}",
            )
            msg.attach(part)
        except Exception as e:
            error_html = f"<hr><p><b>Fehler beim Anhängen des Logs:</b> {e}</p>"
            msg.attach(email.mime.text.MIMEText(error_html, 'html', 'utf-8'))

    try:
        with smtplib.SMTP(config['smtp_server'], config['smtp_port']) as server:
            server.send_message(msg)
        print(f"Benachrichtigung gesendet: '{subject}'")
    except Exception as e:
        print(f"Fehler beim Senden der Benachrichtigung: {e}")

# --- 4. IMAP-Hilfsfunktionen ---

def get_mail_datetime_local(msg):
    """Parst den Date-Header und gibt die lokale Zeit als datetime.datetime zurück."""
    date_tuple = email.utils.parsedate_tz(msg['date'])
    if date_tuple:
        # Konvertiert in lokale Zeit (Timestamp-basiert)
        return datetime.fromtimestamp(email.utils.mktime_tz(date_tuple))
    return None

def get_mail_time(msg):
    """Parst den Date-Header und gibt die lokale Zeit als datetime.time zurück."""
    dt = get_mail_datetime_local(msg)
    return dt.time() if dt else None

def get_mail_date(msg):
    """Gibt das lokale Datum als datetime.date zurück."""
    dt = get_mail_datetime_local(msg)
    return dt.date() if dt else None

def decode_subject(subject):
    if subject:
        return str(email.header.make_header(email.header.decode_header(subject)))
    return ""

def extract_mail_body(msg):
    text_body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            cdisp = str(part.get('Content-Disposition'))
            if ctype == 'text/plain' and 'attachment' not in cdisp:
                try:
                    charset = part.get_content_charset() or 'utf-8'
                    text_body = part.get_payload(decode=True).decode(charset, errors='ignore')
                    break 
                except Exception: continue
    else:
        try:
            charset = msg.get_content_charset() or 'utf-8'
            text_body = msg.get_payload(decode=True).decode(charset, errors='ignore')
        except Exception: pass
    return text_body.strip() 

UID_REGEX = re.compile(r'UID\s+(\d+)')

def get_uid_from_msn(mail, msn):
    """Holt die UID für eine gegebene MSN."""
    status, data = mail.fetch(msn, '(UID)')
    if status == 'OK' and data[0]:
        response_data = data[0].decode('utf-8', errors='ignore')
        match = UID_REGEX.search(response_data)
        if match:
            return match.group(1).encode('utf-8') 
    return None


# --- 5. Haupt-Verarbeitungsfunktion (V0.24: Posteingang wird zuerst geprüft) ---
def check_and_process_emails(logger, config):
    """Die Hauptlogik zur Überprüfung und Verschiebung der E-Mails."""
    
    IMAP_SERVER = config['imap_server']
    EMAIL_ADDRESS = config['email_address']
    EMAIL_PASSWORD = config['email_password']
    INBOX_FOLDER = config['inbox_folder']
    TARGET_FOLDER = config['target_folder'] 
    
    now = datetime.now()
    # IMAP-Suche startet SINCE gestern, um Mails vom Vortag (z.B. 21:00 Uhr) zu erfassen.
    yesterday_imap_format = (now - timedelta(days=1)).strftime('%d-%b-%Y')
    # Startpunkt des 24-Stunden-Relevanzfensters. Nur Mails, die NACH diesem Zeitpunkt gesendet wurden, sind relevant.
    relevance_start_dt = now - timedelta(hours=24) 
    
    check_results = []
    mail = None

    try:
        # --- VERBINDUNG ---
        mail = imaplib.IMAP4_SSL(IMAP_SERVER)
        logger.info(f"Verbindung zu {IMAP_SERVER} hergestellt.")
        mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
        logger.info(f"Erfolgreich als {EMAIL_ADDRESS} angemeldet.")
        
        for expected_mail in config['expected_emails']:
            # Konfigurationswerte holen
            desc = expected_mail.get('description', 'N/A')
            sender = expected_mail.get('sender_contains', '')
            subject = expected_mail.get('subject_contains', '')
            body_text = expected_mail.get('body_must_contain', '--kein bodymatch--')
            if body_text is None: body_text = '--kein bodymatch--'
            expected_by_time_str = expected_mail.get('expected_by_time')
            is_required = expected_mail.get('required', True)

            logger.info(f"--- Prüfe: '{desc}' (Absender: {sender}, Betreff: {subject}) ---")

            result_row = {
                "description": desc,
                "sender_contains": sender,
                "subject_contains": subject,
                "body_must_contain": body_text,
                "is_required": is_required, 
                "result": "FEHLEND"
            }
            
            # --- Zeit-Setup ---
            expected_time_dt = None
            if expected_by_time_str:
                expected_hour, expected_minute = map(int, expected_by_time_str.split(':'))
                expected_time_dt = datetime(now.year, now.month, now.day, expected_hour, expected_minute)
            
            # Berechne den Cutoff-Zeitpunkt für die 24h-Regel im Zielordner.
            if expected_time_dt:
                cutoff_dt = expected_time_dt - timedelta(hours=24)
            else:
                cutoff_dt = now - timedelta(hours=24)
            
            logger.debug(f"  24h-Cutoff für Zielordner-Check: {cutoff_dt.strftime('%Y-%m-%d %H:%M')}")
            logger.debug(f"  24h-Relevanz-Start für Posteingang: {relevance_start_dt.strftime('%Y-%m-%d %H:%M')}")

            found_in_target = False
            found_in_inbox = False
            
            # --- 1. Prüfung im POSTEINGANG (HOHE PRIORITÄT) ---
            logger.debug(f"  Prüfe Posteingang: '{INBOX_FOLDER}' (Suche SINCE {yesterday_imap_format})")
            status_select, data_select = mail.select(INBOX_FOLDER)

            if status_select != 'OK':
                logger.error(f"  FEHLER: Posteingang '{INBOX_FOLDER}' kann nicht ausgewählt werden (Status: {status_select}).")
                result_row["result"] = f"FEHLER: Posteingang '{INBOX_FOLDER}' nicht gefunden."
                check_results.append(result_row)
                continue 
            
            message_count = int(data_select[0])
            if message_count > 0:
                # Serverseitig suchen wir nach Absender, Betreff und SINCE gestern
                search_criteria = []
                if sender: search_criteria.extend(['FROM', f'"{sender}"'])
                if subject: search_criteria.extend(['SUBJECT', f'"{subject}"'])
                search_criteria.extend(['SINCE', yesterday_imap_format]) 

                status, data = mail.search(None, *search_criteria) 

                if status == 'OK':
                    for msn in data[0].split():
                        if not msn: continue

                        status_head, msg_data_head = mail.fetch(msn, '(BODY.PEEK[HEADER.FIELDS (DATE)])')
                        if status_head != 'OK' or not msg_data_head[0]: continue
                        
                        msg_head = email.message_from_bytes(msg_data_head[0][1])
                        
                        mail_dt = get_mail_datetime_local(msg_head)

                        # Hier filtern wir die Mails, die älter als 24 Stunden vor dem aktuellen Skriptlauf sind.
                        if mail_dt and mail_dt < relevance_start_dt:
                            logger.debug(f"  Mail (MSN: {msn.decode('utf-8')}) ist älter als 24h ({mail_dt.strftime('%Y-%m-%d %H:%M')}) und wird ignoriert.")
                            continue
                        
                        # --- 4. Inhalts-Prüfung (Body-Check) ---
                        body_ok = True
                        if body_text != '--kein bodymatch--':
                            status_body, msg_data_body = mail.fetch(msn, '(BODY[])')
                            if status_body == 'OK' and msg_data_body[0]:
                                msg_full = email.message_from_bytes(msg_data_body[0][1])
                                mail_body = extract_mail_body(msg_full)
                                
                                if body_text.lower() not in mail_body.lower():
                                    body_ok = False
                                    logger.warning(f"  Mail (MSN: {msn.decode('utf-8')}) gefunden, aber Text '{body_text}' NICHT im Body.")
                            else:
                                body_ok = False 
                        
                        if not body_ok:
                            continue 

                        # --- 5. VERSCHIEBEN & PÜNKTLICHKEITSPRÜFUNG ---
                        uid = get_uid_from_msn(mail, msn)
                        if not uid:
                            logger.error(f"  FEHLER: Konnte UID für MSN {msn.decode('utf-8')} nicht abrufen.")
                            continue
                            
                        mail_dt = get_mail_datetime_local(msg_head)
                        move_status_suffix = ""
                        
                        # Pünktlichkeitsprüfung
                        if expected_time_dt and mail_dt:
                            expected_dt_for_comparison = datetime(
                                mail_dt.year, 
                                mail_dt.month, 
                                mail_dt.day, 
                                expected_time_dt.hour, 
                                expected_time_dt.minute
                            )
                            
                            if mail_dt > expected_dt_for_comparison:
                                 move_status_suffix = " (WARN - zu spät)"
                                 logger.warning(f"  Mail gefunden, aber Sendezeit ({mail_dt.strftime('%Y-%m-%d %H:%M')}) ist nach der erwarteten Zeit ({expected_dt_for_comparison.strftime('%Y-%m-%d %H:%M')}).")
                            
                        logger.info(f"  E-Mail gefunden und validiert. Verschiebe{move_status_suffix}...")
                        
                        copy_status, _ = mail.uid('COPY', uid, TARGET_FOLDER)
                        
                        if copy_status == 'OK':
                            mail.uid('STORE', uid, '+FLAGS', '\\Deleted')
                            expunge_status, _ = mail.expunge()
                            
                            if expunge_status == 'OK':
                                logger.info(f"  ERFOLG: Mail (UID: {uid.decode('utf-8')}) nach '{TARGET_FOLDER}' verschoben.")
                                result_row["result"] = f"Mail erhalten und verschoben{move_status_suffix}"
                                found_in_inbox = True
                            else:
                                logger.error(f"  FEHLER: Mail kopiert, aber EXPUNGE fehlgeschlagen (Status: {expunge_status}).")
                                result_row["result"] = "FEHLER: Kopiert, aber Löschen fehlgeschlagen"
                        else:
                            logger.error(f"  FEHLER: COPY nach '{TARGET_FOLDER}' fehlgeschlagen (Status: {copy_status}).")
                            result_row["result"] = "FEHLER: Kopieren fehlgeschlagen"

                        # Da wir Priorität auf die neueste Mail legen, beenden wir die Suche, sobald die erste gültige Mail gefunden und verschoben wurde.
                        if found_in_inbox:
                            break 
            
            # Wenn eine Mail im Posteingang gefunden und verarbeitet wurde, fahren wir mit der nächsten Konfiguration fort.
            if found_in_inbox:
                check_results.append(result_row)
                continue

            # --- 2. Prüfung im ZIELORDNER (FALLBACK) ---
            logger.debug(f"  Prüfe Zielordner: '{TARGET_FOLDER}' (nur, falls nicht im Posteingang gefunden)")
            status_select, data_select = mail.select(TARGET_FOLDER)
            
            if status_select != 'OK':
                logger.error(f"  FEHLER: Zielordner '{TARGET_FOLDER}' kann nicht ausgewählt werden (Status: {status_select}).")
                # Wir setzen hier keinen neuen result_row-Status, da der Fehler bereits im Posteingang festgestellt wurde (falls er dort nicht gefunden wurde).
                # Der "FEHLEND"-Status unten wird den Fehler abdecken, wenn der Zielordner nicht gefunden wird.
                pass 
            else:
                search_criteria = []
                if sender: search_criteria.extend(['FROM', f'"{sender}"'])
                if subject: search_criteria.extend(['SUBJECT', f'"{subject}"'])
                status, data = mail.search(None, *search_criteria) 
                
                if status == 'OK' and data[0]:
                    for msn in data[0].split():
                        if not msn: continue
                        
                        status_head, msg_data_head = mail.fetch(msn, '(BODY.PEEK[HEADER.FIELDS (DATE)])')
                        if status_head != 'OK' or not msg_data_head[0]: continue
                        msg_head = email.message_from_bytes(msg_data_head[0][1])
                        
                        mail_dt = get_mail_datetime_local(msg_head)
                        
                        # Prüfe, ob die Mail im Zielordner noch "relevant" ist (jünger als 24h vor der erwarteten Zeit heute).
                        if mail_dt and mail_dt >= cutoff_dt:
                            logger.info(f"  E-Mail '{desc}' bereits im Zielordner gefunden (Sendezeit: {mail_dt.strftime('%Y-%m-%d %H:%M')}).")
                            result_row["result"] = "Mail bereits im Zielordner"
                            found_in_target = True
                            break
                        elif mail_dt:
                            logger.debug(f"  E-Mail '{desc}' gefunden, aber zu alt (Sendezeit: {mail_dt.strftime('%Y-%m-%d %H:%M')}).")
            
            if found_in_target:
                check_results.append(result_row)
                continue

            # Finale Status-Zuweisung für FEHLEND
            if not found_in_inbox and not found_in_target:
                if is_required:
                    result_row["result"] = "FEHLEND - zwingend"
                    logger.warning(f"  FEHLEND (Zwingend): Mail '{desc}' wurde nicht gefunden.")
                else:
                    result_row["result"] = "FEHLEND - optional"
                    logger.info(f"  FEHLEND (Optional): Mail '{desc}' wurde nicht gefunden.")

            check_results.append(result_row) 

        # --- Schleife beendet ---
        return check_results

    finally:
        if mail:
            try:
                mail.logout()
                logger.info("Verbindung zum IMAP-Server geschlossen.")
            except Exception:
                pass 
                
# --- 6. Status-Zusammenfassung (unverändert) ---
def calculate_summary(check_results):
    """Berechnet die Zähler und den Gesamtstatus aus den Prüfergebnissen."""
    
    total_required = 0
    passed_required = 0
    total_optional = 0
    passed_optional = 0
    
    status_counts = {
        "ok": 0,
        "warn": 0,
        "fail": 0,
        "fehlend_zwingend": 0,
        "fehlend_optional": 0,
        "fehler_skript": 0,
        "zu_spaet": 0,
        "bereits_im_zielordner": 0
    }
    
    for row in check_results:
        result = row['result']
        is_required = row.get('is_required', True)
        
        # 1. Zähler für die Gesamtzahl der Checks
        if is_required:
            total_required += 1
        else:
            total_optional += 1
            
        # 2. Status und Zähler
        
        if "FEHLER" in result:
            status_counts["fehler_skript"] += 1
            status_counts["fail"] += 1
            
        elif "FEHLEND - zwingend" in result:
            status_counts["fehlend_zwingend"] += 1
            status_counts["fail"] += 1
            
        elif "FEHLEND - optional" in result:
            status_counts["fehlend_optional"] += 1
            status_counts["warn"] += 1
            
        elif "WARN - zu spät" in result:
            status_counts["zu_spaet"] += 1
            status_counts["warn"] += 1
            # Zählt als bestanden, da Mail gefunden wurde
            if is_required: passed_required += 1
            else: passed_optional += 1
            
        elif "Mail bereits im Zielordner" in result:
            status_counts["bereits_im_zielordner"] += 1
            status_counts["ok"] += 1
            # Zählt als bestanden, da Mail gefunden wurde
            if is_required: passed_required += 1
            else: passed_optional += 1
            
        elif "Mail erhalten und verschoben" in result:
            status_counts["ok"] += 1
            # Zählt als bestanden
            if is_required: passed_required += 1
            else: passed_optional += 1

    # 3. Gesamtstatus bestimmen (Hierarchie: FAIL > WARN > OK)
    if status_counts["fail"] > 0:
        overall_status = "FAIL"
    elif status_counts["warn"] > 0:
        overall_status = "WARN"
    else:
        overall_status = "OK"
        
    return {
        "overall_status": overall_status,
        "total_required": total_required,
        "passed_required": passed_required,
        "total_optional": total_optional,
        "passed_optional": passed_optional,
        "status_counts": status_counts,
        "ok_count": status_counts["ok"],
        "warn_count": status_counts["warn"],
        # Fehlend ist die Summe der expliziten Fehlend-Fälle
        "fehlend_count": status_counts["fehlend_zwingend"] + status_counts["fehlend_optional"]
    }

def write_summary_log(summary, log_dir="log"):
    """Schreibt die Zusammenfassung in die runsummary.log Datei im gewünschten Format."""
    
    SUMMARY_FILE_PATH = os.path.join(log_dir, 'runsummary.log')
    timestamp_str = datetime.now().strftime('%Y-%m-%d_%H:%M')
    
    log_line = (
        f"letzter run: {timestamp_str} -- "
        f"Status [{summary['overall_status']}] -- "
        f"zwingend {summary['passed_required']}/{summary['total_required']}, "
        f"optional {summary['passed_optional']}/{summary['total_optional']} -- "
        f"ok {summary['ok_count']}, "
        f"warn {summary['warn_count']}, "
        f"fehlend {summary['fehlend_count']}\n"
    )
    
    try:
        with open(SUMMARY_FILE_PATH, 'a', encoding='utf-8') as f:
            f.write(log_line)
    except Exception as e:
        print(f"WARNUNG: Konnte runsummary.log nicht schreiben: {e}")


# --- 7. HTML-Report Erstellung (unverändert) ---
def generate_html_report(check_results):
    """Erstellt den HTML-Body für die E-Mail."""
    
    html = """
    <html>
    <head>
    <style>
        body { font-family: Arial, sans-serif; }
        table { 
            border-collapse: collapse; 
            width: 95%; 
            margin: 20px 0;
            font-size: 14px;
        }
        th, td { 
            border: 1px solid #ddd; 
            padding: 8px; 
            text-align: left; 
            white-space: nowrap;
        }
        th { 
            background-color: #f2f2f2; 
            font-weight: bold;
        }
        tr.status-ok { background-color: #e6ffed; } 
        tr.status-warn { background-color: #fffbe6; } /* Gelb: Optional fehlend, Zu spät gefunden */
        tr.status-fail { background-color: #ffe6e6; } /* Rot: Zwingend fehlend, Fehler */
    </style>
    </head>
    <body>
    <h2>E-Mail Monitor Report</h2>
    <table>
        <tr>
            <th>Description</th>
            <th>Sender (contains)</th>
            <th>Subject (contains)</th>
            <th>Body (must contain)</th>
            <th>Result</th>
        </tr>
    """

    for row in check_results:
        result_text = row.get("result", "N/A")
        
        status_class = "status-ok" 
        
        if "FEHLEND - optional" in result_text or "WARN - zu spät" in result_text:
            status_class = "status-warn"
        if "FEHLEND - zwingend" in result_text or "FEHLER" in result_text:
            status_class = "status-fail"
            
        if result_text == "Mail bereits im Zielordner":
            status_class = "status-ok" 
            
        html += f'<tr class="{status_class}">'
        html += f'<td>{row.get("description", "N/A")}</td>'
        html += f'<td>{row.get("sender_contains", "N/A")}</td>'
        html += f'<td>{row.get("subject_contains", "N/A")}</td>'
        html += f'<td>{row.get("body_must_contain", "N/A")}</td>'
        html += f'<td><b>{result_text}</b></td>'
        html += '</tr>'

    html += "</table></body></html>"
    return html

# --- 8. Main-Funktion (unverändert) ---
def main():
    config = load_config('config.yaml')
    logger, log_file_path = setup_logging(config)
    
    check_results = []
    summary = None
    
    try:
        check_results = check_and_process_emails(logger, config)
        
        summary = calculate_summary(check_results)
        subject_prefix = summary["overall_status"]
            
    except Exception as e:
        logger.critical(f"Kritisches Versagen des Skripts: {e}", exc_info=True)
        check_results.append({
            "description": "SKRIPT-ABSTURZ",
            "sender_contains": "N/A",
            "subject_contains": "N/A",
            "body_must_contain": "N/A",
            "is_required": True,
            "result": f"FEHLER: {e}"
        })
        summary = calculate_summary(check_results)
        subject_prefix = summary["overall_status"]
    
    finally:
        if summary:
            write_summary_log(summary)
            
        body_html = generate_html_report(check_results)
        
        subject = f"{subject_prefix} - E-Mail Monitor Report ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
        send_notification_email(config, subject, body_html, log_file_path)
        
        logger.info("Skriptlauf beendet.")

if __name__ == "__main__":
    main()
