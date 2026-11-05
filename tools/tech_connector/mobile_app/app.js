// Tech Connector Mobile Remote App with Universal i18n & Graph Engine
"use strict";

const universalLanguages = [
  { code: "en", name: "English", flag: "🇬🇧" },
  { code: "es", name: "Español", flag: "🇪🇸" },
  { code: "fr", name: "Français", flag: "🇫🇷" },
  { code: "de", name: "Deutsch", flag: "🇩🇪" },
  { code: "zh", name: "中文 (简体)", flag: "🇨🇳" },
  { code: "zh-TW", name: "中文 (繁體)", flag: "🇹🇼" },
  { code: "ja", name: "日本語", flag: "🇯🇵" },
  { code: "ko", name: "한국어", flag: "🇰🇷" },
  { code: "pt", name: "Português", flag: "🇵🇹" },
  { code: "it", name: "Italiano", flag: "🇮🇹" },
  { code: "ru", name: "Русский", flag: "🇷🇺" },
  { code: "ar", name: "العربية", flag: "🇸🇦", rtl: true },
  { code: "hi", name: "हिन्दी", flag: "🇮🇳" },
  { code: "bn", name: "বাংলা", flag: "🇧🇩" },
  { code: "pa", name: "ਪੰਜਾਬੀ", flag: "🇮🇳" },
  { code: "jv", name: "Basa Jawa", flag: "🇮🇩" },
  { code: "vi", name: "Tiếng Việt", flag: "🇻🇳" },
  { code: "te", name: "తెలుగు", flag: "🇮🇳" },
  { code: "mr", name: "मराठी", flag: "🇮🇳" },
  { code: "ta", name: "தமிழ்", flag: "🇮🇳" },
  { code: "ur", name: "اردو", flag: "🇵🇰", rtl: true },
  { code: "tr", name: "Türkçe", flag: "🇹🇷" },
  { code: "th", name: "ไทย", flag: "🇹🇭" },
  { code: "gu", name: "ગુજરાતી", flag: "🇮🇳" },
  { code: "fa", name: "فارسی", flag: "🇮🇷", rtl: true },
  { code: "pl", name: "Polski", flag: "🇵🇱" },
  { code: "ps", name: "پښتو", flag: "🇦🇫", rtl: true },
  { code: "kn", name: "ಕನ್ನಡ", flag: "🇮🇳" },
  { code: "ml", name: "മലയാളം", flag: "🇮🇳" },
  { code: "su", name: "Basa Sunda", flag: "🇮🇩" },
  { code: "ha", name: "Hausa", flag: "🇳🇬" },
  { code: "or", name: "ଓଡ଼ିଆ", flag: "🇮🇳" },
  { code: "my", name: "မြန်မာစာ", flag: "🇲🇲" },
  { code: "uk", name: "Українська", flag: "🇺🇦" },
  { code: "fil", name: "Filipino / Tagalog", flag: "🇵🇭" },
  { code: "sw", name: "Kiswahili", flag: "🇰🇪" },
  { code: "uz", name: "Oʻzbekcha", flag: "🇺🇿" },
  { code: "ro", name: "Română", flag: "🇷🇴" },
  { code: "nl", name: "Nederlands", flag: "🇳🇱" },
  { code: "el", name: "Ελληνικά", flag: "🇬🇷" },
  { code: "hu", name: "Magyar", flag: "🇭🇺" },
  { code: "cs", name: "Čeština", flag: "🇨🇿" },
  { code: "sv", name: "Svenska", flag: "🇸🇪" },
  { code: "he", name: "עברית", flag: "🇮🇱", rtl: true },
  { code: "fi", name: "Suomi", flag: "🇫🇮" },
  { code: "no", name: "Norsk", flag: "🇳🇴" },
  { code: "da", name: "Dansk", flag: "🇩🇰" },
  { code: "id", name: "Bahasa Indonesia", flag: "🇮🇩" },
  { code: "ms", name: "Bahasa Melayu", flag: "🇲🇾" },
  { code: "am", name: "አማርኛ", flag: "🇪🇹" },
];

const rtlLanguages = new Set(["ar", "he", "fa", "ur", "ps", "sd", "yi", "ug", "ckb", "dv"]);

const i18n = {
  en: {
    workstation_pair: "Connect your workstation", tab_2fa: "🛡️ 2FA Security", two_factor_title: "Two-Factor Authentication", two_factor_help: "Enter the 6-digit security code displayed on your workstation.", verify_2fa_btn: "Verify 2FA Code", resend_2fa_btn: "Request New Code on PC",
    pair_description: "Scan once to control pipelines, monitor jobs, and use your desktop tools from this device.",
    tab_qr: "📸 QR Scanner",
    tab_autodetect: "🔍 Auto-Detect LAN",
    tab_manual: "🔑 Token / Link",
    scan_qr_btn: "Scan Workstation QR Code",
    point_camera_help: "Point your camera at the QR code shown in Tech Connector on your workstation.",
    lan_scan_help: "Scan your local network for running Tech Connector workstations.",
    auto_detect_btn: "⚡ Auto-Detect Workstation",
    manual_link_help: "Paste the full connection link or token from Tech Connector menu.",
    connect_btn: "Connect",
    header_subtitle: "Mobile Control Surface & Live Stream",
    connecting: "Connecting",
    repair_btn: "⚡ Re-Pair",
    install_btn: "Install App",
    refresh_btn: "Refresh",
  },
  es: {
    workstation_pair: "Emparejar Estación de Trabajo",
    pair_description: "Empareja tu dispositivo móvil con tu PC para controlar pipelines, crear grafos y transmitir vistas en vivo.",
    tab_qr: "📸 Escáner QR",
    tab_autodetect: "🔍 Auto-Detectar LAN",
    tab_manual: "🔑 Token / Enlace",
    scan_qr_btn: "Escanear Código QR",
    point_camera_help: "Apunta la cámara al código QR que aparece en Tech Connector en tu PC.",
    lan_scan_help: "Busca estaciones de trabajo Tech Connector en tu red local.",
    auto_detect_btn: "⚡ Detectar Estación",
    manual_link_help: "Pega el enlace completo de conexión o el token.",
    connect_btn: "Conectar",
    header_subtitle: "Superficie de Control Móvil y Transmisión",
    connecting: "Conectando",
    repair_btn: "⚡ Re-Emparejar",
    install_btn: "Instalar App",
    refresh_btn: "Actualizar",
  },
  fr: {
    workstation_pair: "Appairer la Station",
    pair_description: "Appairez votre appareil mobile avec votre PC pour contrôler les pipelines et diffuser les vues en direct.",
    tab_qr: "📸 Scanner QR",
    tab_autodetect: "🔍 Auto-Détection LAN",
    tab_manual: "🔑 Jeton / Lien",
    scan_qr_btn: "Scanner le Code QR",
    point_camera_help: "Pointez votre caméra vers le code QR affiché sur votre PC.",
    lan_scan_help: "Recherchez les stations Tech Connector sur votre réseau local.",
    auto_detect_btn: "⚡ Détecter la Station",
    manual_link_help: "Collez le lien complet de connexion ou le jeton.",
    connect_btn: "Connecter",
    header_subtitle: "Surface de Contrôle Mobile et Flux en Direct",
    connecting: "Connexion",
    repair_btn: "⚡ Réappairer",
    install_btn: "Installer l'App",
    refresh_btn: "Actualiser",
  },
  de: {
    workstation_pair: "Workstation Koppeln",
    pair_description: "Koppeln Sie Ihr Mobilgerät mit Ihrer Workstation zur Steuerung von Pipelines und Live-Streams.",
    tab_qr: "📸 QR Scanner",
    tab_autodetect: "🔍 LAN Auto-Erkennung",
    tab_manual: "🔑 Token / Link",
    scan_qr_btn: "QR-Code Scannen",
    point_camera_help: "Richten Sie Ihre Kamera auf den QR-Code in Tech Connector.",
    lan_scan_help: "Suchen Sie im lokalen Netzwerk nach laufenden Workstations.",
    auto_detect_btn: "⚡ Workstation Erkennen",
    manual_link_help: "Fügen Sie den vollständigen Verbindungslink oder Token ein.",
    connect_btn: "Verbinden",
    header_subtitle: "Mobile Steuerung & Live-Stream",
    connecting: "Verbinden...",
    repair_btn: "⚡ Neu Koppeln",
    install_btn: "App Installieren",
    refresh_btn: "Aktualisieren",
  },
  zh: {
    workstation_pair: "配对工作站",
    pair_description: "将移动设备与桌面工作站配对，控制管线、构建图表并实时流式传输视图。",
    tab_qr: "📸 扫码配对",
    tab_autodetect: "🔍 局域网自动检测",
    tab_manual: "🔑 令牌 / 链接",
    scan_qr_btn: "扫描工作站二维码",
    point_camera_help: "将摄像头对准电脑上 Tech Connector 显示的二维码。",
    lan_scan_help: "扫描本地网络中正在运行的工作站。",
    auto_detect_btn: "⚡ 自动检测工作站",
    manual_link_help: "粘贴完整的连接链接或令牌。",
    connect_btn: "连接",
    header_subtitle: "移动控制面板与实时流",
    connecting: "连接中",
    repair_btn: "⚡ 重新配对",
    install_btn: "安装应用",
    refresh_btn: "刷新",
  },
  ja: {
    workstation_pair: "ワークステーションペアリング",
    pair_description: "モバイル端末をPCとペアリングして、パイプラインの制御やライブ配信を行います。",
    tab_qr: "📸 QRスキャナー",
    tab_autodetect: "🔍 LAN自動検出",
    tab_manual: "🔑 トークン / リンク",
    scan_qr_btn: "QRコードをスキャン",
    point_camera_help: "カメラをPCのTech Connectorに表示されたQRコードに向けてください。",
    lan_scan_help: "ローカルネットワーク内のワークステーションを検索します。",
    auto_detect_btn: "⚡ ワークステーション自動検出",
    manual_link_help: "接続リンクまたはトークンを貼り付けてください。",
    connect_btn: "接続",
    header_subtitle: "モバイルコントロール＆ライブストリーム",
    connecting: "接続中",
    repair_btn: "⚡ 再ペアリング",
    install_btn: "アプリをインストール",
    refresh_btn: "更新",
  },
  ko: {
    workstation_pair: "워크스테이션 페어링",
    pair_description: "모바일 기기를 PC와 연결하여 파이프라인 제어 및 라이브 뷰 스트리밍을 실행합니다.",
    tab_qr: "📸 QR 스캐너",
    tab_autodetect: "🔍 LAN 자동 감지",
    tab_manual: "🔑 토큰 / 링크",
    scan_qr_btn: "QR 코드 스캔",
    point_camera_help: "PC 화면의 Tech Connector QR 코드를 카메라로 비춰주세요.",
    lan_scan_help: "로컬 네트워크에서 실행 중인 워크스테이션을 검색합니다.",
    auto_detect_btn: "⚡ 워크스테이션 자동 감지",
    manual_link_help: "전체 연결 링크 또는 토큰을 붙여넣으세요.",
    connect_btn: "연결",
    header_subtitle: "모바일 제어 및 라이브 스트림",
    connecting: "연결 중",
    repair_btn: "⚡ 재페어링",
    install_btn: "앱 설치",
    refresh_btn: "새로고침",
  },
  pt: {
    workstation_pair: "Emparelhar Estação",
    pair_description: "Emparelhe seu dispositivo móvel com sua estação de trabalho para controlar pipelines e transmissão ao vivo.",
    tab_qr: "📸 Leitor QR",
    tab_autodetect: "🔍 Detecção LAN",
    tab_manual: "🔑 Token / Link",
    scan_qr_btn: "Escanear QR Code",
    point_camera_help: "Aponte a câmera para o QR Code exibido no Tech Connector.",
    lan_scan_help: "Procure estações de trabalho ativas na sua rede local.",
    auto_detect_btn: "⚡ Detectar Estação",
    manual_link_help: "Cole o link de conexão completo ou o token.",
    connect_btn: "Conectar",
    header_subtitle: "Superfície de Controle Móvel e Transmissão",
    connecting: "Conectando",
    repair_btn: "⚡ Reemparelhar",
    install_btn: "Instalar App",
    refresh_btn: "Atualizar",
  },
  it: {
    workstation_pair: "Associa Workstation",
    pair_description: "Associa il tuo dispositivo mobile alla tua workstation per controllare le pipeline e lo streaming live.",
    tab_qr: "📸 Scanner QR",
    tab_autodetect: "🔍 Rileva in LAN",
    tab_manual: "🔑 Token / Link",
    scan_qr_btn: "Scansiona Codice QR",
    point_camera_help: "Inquadra il codice QR mostrato in Tech Connector sul PC.",
    lan_scan_help: "Cerca workstation attive nella tua rete locale.",
    auto_detect_btn: "⚡ Rileva Workstation",
    manual_link_help: "Incolla il link di connessione completo o il token.",
    connect_btn: "Connetti",
    header_subtitle: "Superficie di Controllo Mobile e Streaming",
    connecting: "Connessione...",
    repair_btn: "⚡ Riassocia",
    install_btn: "Installa App",
    refresh_btn: "Aggiorna",
  },
  ru: {
    workstation_pair: "Спряжение с ПК",
    pair_description: "Свяжите мобильное устройство с рабочей станцией для управления пайплайнами и трансляции в реальном времени.",
    tab_qr: "📸 QR Сканер",
    tab_autodetect: "🔍 Автопоиск в LAN",
    tab_manual: "🔑 Токен / Ссылка",
    scan_qr_btn: "Сканировать QR-код",
    point_camera_help: "Наведите камеру на QR-код в Tech Connector на ПК.",
    lan_scan_help: "Поиск рабочих станций в вашей локальной сети.",
    auto_detect_btn: "⚡ Найти ПК",
    manual_link_help: "Вставьте полную ссылку подключения или токен.",
    connect_btn: "Подключиться",
    header_subtitle: "Панель управления и трансляция",
    connecting: "Подключение...",
    repair_btn: "⚡ Повторить связь",
    install_btn: "Установить",
    refresh_btn: "Обновить",
  },
  ar: {
    workstation_pair: "اقتران محطة العمل",
    pair_description: "اقرن جهازك المحمول بمحطة العمل للتحكم في الأنابيب وبناء المخططات والبث المباشر.",
    tab_qr: "📸 ماسح QR",
    tab_autodetect: "🔍 الكشف التلقائي LAN",
    tab_manual: "🔑 رمز / رابط",
    scan_qr_btn: "مسح رمز QR",
    point_camera_help: "وجّه الكاميرا إلى رمز QR المعروض في Tech Connector على جهازك.",
    lan_scan_help: "ابحث في الشبكة المحلية عن محطات العمل النشطة.",
    auto_detect_btn: "⚡ كشف محطة العمل",
    manual_link_help: "الصق رابط الاتصال الكامل أو الرمز المميز.",
    connect_btn: "اتصال",
    header_subtitle: "لوحة التحكم المحمولة والبث المباشر",
    connecting: "جاري الاتصال",
    repair_btn: "⚡ إعادة الاقتران",
    install_btn: "تثبيت التطبيق",
    refresh_btn: "تحديث",
  },
  hi: {
    workstation_pair: "वर्कस्टेशन पेयरिंग",
    pair_description: "पाइपलाइन नियंत्रित करने और लाइव स्ट्रीम के लिए अपने मोबाइल को वर्कस्टेशन से जोड़ें।",
    tab_qr: "📸 QR स्कैनर",
    tab_autodetect: "🔍 ऑटो-डिटेक्ट LAN",
    tab_manual: "🔑 टोकन / लिंक",
    scan_qr_btn: "QR कोड स्कैन करें",
    point_camera_help: "अपने पीसी पर Tech Connector में दिखाई दे रहे QR कोड पर कैमरा ले जाएं।",
    lan_scan_help: "अपने स्थानीय नेटवर्क पर सक्रिय वर्कस्टेशन खोजें।",
    auto_detect_btn: "⚡ वर्कस्टेशन डिटेक्ट करें",
    manual_link_help: "पूरा कनेक्शन लिंक या टोकन पेस्ट करें।",
    connect_btn: "कनेक्ट करें",
    header_subtitle: "मोबाइल कंट्रोल और लाइव स्ट्रीम",
    connecting: "कनेक्ट हो रहा है",
    repair_btn: "⚡ पुनः पेयर करें",
    install_btn: "ऐप इंस्टॉल करें",
    refresh_btn: "रिफ्रेश",
  },
  nl: {
    workstation_pair: "Koppel Workstation",
    pair_description: "Koppel je mobiele apparaat met je workstation om pipelines te beheren en live te streamen.",
    tab_qr: "📸 QR Scanner",
    tab_autodetect: "🔍 Auto-Detect LAN",
    tab_manual: "🔑 Token / Link",
    scan_qr_btn: "Scan QR Code",
    point_camera_help: "Richt je camera op de QR-code in Tech Connector op je PC.",
    lan_scan_help: "Zoek in je lokale netwerk naar actieve workstations.",
    auto_detect_btn: "⚡ Detecteer Workstation",
    manual_link_help: "Plak de volledige verbindingslink of token.",
    connect_btn: "Verbinden",
    header_subtitle: "Mobiel Bedieningspaneel & Live Stream",
    connecting: "Verbinden...",
    repair_btn: "⚡ Herkoppelen",
    install_btn: "App Installeren",
    refresh_btn: "Vernieuwen",
  },
  tr: {
    workstation_pair: "İstasyon Eşleştirme",
    pair_description: "Mobil cihazınızı iş istasyonunuzla eşleştirerek boru hatlarını yönetin ve canlı yayın yapın.",
    tab_qr: "📸 QR Tarayıcı",
    tab_autodetect: "🔍 Otomatik Oturum LAN",
    tab_manual: "🔑 Jeton / Bağlantı",
    scan_qr_btn: "QR Kodunu Tara",
    point_camera_help: "Kameranızı PC'deki Tech Connector QR koduna doğrultun.",
    lan_scan_help: "Yerel ağınızdaki çalışan iş istasyonlarını arayın.",
    auto_detect_btn: "⚡ İstasyonu Algıla",
    manual_link_help: "Tam bağlantı adresini veya jetonu yapıştırın.",
    connect_btn: "Bağlan",
    header_subtitle: "Mobil Kontrol Yüzeyi ve Canlı Yayın",
    connecting: "Bağlanıyor...",
    repair_btn: "⚡ Yeniden Eşle",
    install_btn: "Uygulamayı Yükle",
    refresh_btn: "Yenile",
  },
  pl: {
    workstation_pair: "Parowanie Stacji",
    pair_description: "Sparuj urządzenie mobilne ze stacją roboczą, aby sterować potokami i transmitować na żywo.",
    tab_qr: "📸 Skaner QR",
    tab_autodetect: "🔍 Wykryj w LAN",
    tab_manual: "🔑 Token / Link",
    scan_qr_btn: "Skanuj Kod QR",
    point_camera_help: "Skieruj aparat na kod QR w Tech Connector na komputerze.",
    lan_scan_help: "Szukaj aktywnych stacji w sieci lokalnej.",
    auto_detect_btn: "⚡ Wykryj Stację",
    manual_link_help: "Wklej pełny link połączenia lub token.",
    connect_btn: "Połącz",
    header_subtitle: "Mobilny Panel Sterowania i Stream",
    connecting: "Łączenie...",
    repair_btn: "⚡ Sparuj Ponownie",
    install_btn: "Zainstaluj Aplikację",
    refresh_btn: "Odśwież",
  },
};

const statusTranslations = {
  en: { running: "Running", completed: "Completed", failed: "Failed", pending: "Pending", cancelled: "Cancelled", active: "Active", finished: "Finished", online: "Online", offline: "Offline", no_jobs: "No active jobs", no_finished: "No finished jobs", no_events: "No live events" },
  es: { running: "Ejecutando", completed: "Completado", failed: "Fallido", pending: "Pendiente", cancelled: "Cancelado", active: "Activo", finished: "Finalizado", online: "En línea", offline: "Desconectado", no_jobs: "Sin tareas activas", no_finished: "Sin tareas finalizadas", no_events: "Sin eventos" },
  fr: { running: "En cours", completed: "Terminé", failed: "Échec", pending: "En attente", cancelled: "Annulé", active: "Actif", finished: "Terminé", online: "En ligne", offline: "Hors ligne", no_jobs: "Aucune tâche active", no_finished: "Aucune tâche terminée", no_events: "Aucun événement" },
  de: { running: "Läuft", completed: "Abgeschlossen", failed: "Fehlgeschlagen", pending: "Ausstehend", cancelled: "Abgebrochen", active: "Aktiv", finished: "Beendet", online: "Online", offline: "Offline", no_jobs: "Keine aktiven Aufgaben", no_finished: "Keine beendeten Aufgaben", no_events: "Keine Ereignisse" },
  zh: { running: "运行中", completed: "已完成", failed: "失败", pending: "等待中", cancelled: "已取消", active: "活动", finished: "已结束", online: "在线", offline: "离线", no_jobs: "无活动任务", no_finished: "无已完成任务", no_events: "无实时事件" },
  ja: { running: "実行中", completed: "完了", failed: "失敗", pending: "保留中", cancelled: "キャンセル済み", active: "アクティブ", finished: "終了", online: "オンライン", offline: "オフライン", no_jobs: "アクティブなジョブなし", no_finished: "終了したジョブなし", no_events: "イベントなし" },
  ko: { running: "실행 중", completed: "완료됨", failed: "실패함", pending: "대기 중", cancelled: "취소됨", active: "활성", finished: "종료됨", online: "온라인", offline: "오프라인", no_jobs: "활성 작업 없음", no_finished: "종료된 작업 없음", no_events: "이벤트 없음" },
  pt: { running: "Em execução", completed: "Concluído", failed: "Falhou", pending: "Pendente", cancelled: "Cancelado", active: "Ativo", finished: "Finalizado", online: "Online", offline: "Offline", no_jobs: "Sem tarefas ativas", no_finished: "Sem tarefas finalizadas", no_events: "Sem eventos" },
  it: { running: "In esecuzione", completed: "Completato", failed: "Fallito", pending: "In attesa", cancelled: "Annullato", active: "Attivo", finished: "Terminato", online: "Online", offline: "Offline", no_jobs: "Nessun lavoro attivo", no_finished: "Nessun lavoro terminato", no_events: "Nessun evento" },
  ru: { running: "Выполняется", completed: "Завершено", failed: "Ошибка", pending: "В очереди", cancelled: "Отменено", active: "Активно", finished: "Завершено", online: "В сети", offline: "Офлайн", no_jobs: "Нет активных задач", no_finished: "Нет завершенных задач", no_events: "Нет событий" },
  ar: { running: "قيد التشغيل", completed: "مكتمل", failed: "فشل", pending: "معلق", cancelled: "ملغى", active: "نشط", finished: "منتهي", online: "متصل", offline: "غير متصل", no_jobs: "لا توجد مهام نشطة", no_finished: "لا توجد مهام منتهية", no_events: "لا توجد أحداث" },
  hi: { running: "चल रहा है", completed: "पूरा हुआ", failed: "विफल", pending: "लंबित", cancelled: "रद्द किया गया", active: "सक्रिय", finished: "समाप्त", online: "ऑनलाइन", offline: "ऑफ़लाइन", no_jobs: "कोई सक्रिय कार्य नहीं", no_finished: "कोई समाप्त कार्य नहीं", no_events: "कोई लाइव ईवेंट नहीं" },
  nl: { running: "Bezig", completed: "Voltooid", failed: "Mislukt", pending: "In afwachting", cancelled: "Geannuleerd", active: "Actief", finished: "Voltooid", online: "Online", offline: "Offline", no_jobs: "Geen actieve taken", no_finished: "Geen voltooide taken", no_events: "Geen gebeurtenissen" },
  tr: { running: "Çalışıyor", completed: "Tamamlandı", failed: "Başarısız", pending: "Beklemede", cancelled: "İptal edildi", active: "Etkin", finished: "Bitti", online: "Çevrimiçi", offline: "Çevrimdışı", no_jobs: "Etkin iş yok", no_finished: "Biten iş yok", no_events: "Canlı olay yok" },
  pl: { running: "W trakcie", completed: "Zakończono", failed: "Niepowodzenie", pending: "Oczekuje", cancelled: "Anulowano", active: "Aktywny", finished: "Zakończony", online: "Online", offline: "Offline", no_jobs: "Brak aktywnych zadań", no_finished: "Brak zakończonych zadań", no_events: "Brak zdarzeń" },
};

function getSystemLanguage() {
  const stored = localStorage.aiStudioRemoteLang;
  if (stored && (i18n[stored] || universalLanguages.some((l) => l.code === stored))) return stored;
  const navLang = (navigator.language || "").split("-")[0].toLowerCase();
  return i18n[navLang] ? navLang : "en";
}

let currentLang = getSystemLanguage();

function populateLanguageSelects() {
  const optionsHtml = universalLanguages.map((l) => `<option value="${l.code}">${l.flag} ${l.name}</option>`).join("");
  document.querySelectorAll(".lang-select").forEach((select) => {
    const val = select.value || currentLang;
    select.innerHTML = optionsHtml;
    select.value = val;
  });
}

function translateStatus(key) {
  const langDict = statusTranslations[currentLang] || statusTranslations.en;
  return langDict[key.toLowerCase()] || key;
}

function applyTranslations(lang) {
  currentLang = lang || currentLang;
  localStorage.aiStudioRemoteLang = currentLang;

  document.documentElement.dir = rtlLanguages.has(currentLang) ? "rtl" : "ltr";
  document.documentElement.lang = currentLang;

  populateLanguageSelects();

  const dict = i18n[currentLang] || i18n.en;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    if (dict[key]) {
      el.textContent = dict[key];
    }
  });
}

const params = new URLSearchParams(location.search);
const fragmentParams = new URLSearchParams(location.hash.replace(/^#/, ""));
const compactRelayPair = fragmentParams.get("p") || "";
const defaultRelayBase = "https://theentireworld.net/v1/mobile-relay/index.php";
if ("serviceWorker" in navigator && location.protocol.startsWith("http")) {
  window.addEventListener("load", () => navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {}));
}
const state = {
  token: params.get("token") || localStorage.aiStudioRemoteToken || "",
  serverBase: params.get("server") || localStorage.aiStudioRemoteServerBase || "",
  pairingCode: params.get("pair") || "",
  relayBase: fragmentParams.get("relay_base") || params.get("relay_base") || localStorage.aiStudioRelayBase || (compactRelayPair ? defaultRelayBase : ""),
  relaySession: fragmentParams.get("relay_session") || params.get("relay_session") || localStorage.aiStudioRelaySession || "",
  relayPairingCode: fragmentParams.get("relay_pair") || params.get("relay_pair") || compactRelayPair,
  relayToken: localStorage.aiStudioRelayToken || "",
  relayKey: fragmentParams.get("relay_key") || fragmentParams.get("k") || localStorage.aiStudioRelayKey || "",
  relayCryptoKey: null,
  pairingStream: null,
  status: {},
  applications: [],
  applicationProgress: {},
  pipelines: [],
  activeJobs: [],
  finishedJobs: [],
  events: [],
  jobSteps: [],
  installPrompt: null,
  pressTimer: null,
  scale: 1,
  connected: false,
  lastConnectedAt: Number(localStorage.aiStudioLastConnectedAt || 0),
  workstationName: localStorage.aiStudioWorkstationName || "",
  companionJobFilter: "all",
  projectLibrary: {
    roots: [],
    rootId: "",
    folder: "",
    query: "",
    kind: "all",
    folders: [],
    files: [],
    selectedFileIds: new Set(),
    pipelines: [],
    preflight: null,
    loaded: false,
  },
};
if (!state.token && state.relayToken) state.token = state.relayToken;

const graphState = {
  pipeline_id: "",
  name: "Mobile Graph Workflow",
  host: "general",
  goal: "",
  nodes: [
    {
      id: "node_1",
      label: "inspect_scene",
      package: "Maya",
      type: "Inspect",
      detail: "Read active Maya scene, camera, and hierarchy",
      params: [{ name: "file_path", annotation: "file_path" }],
      outputs: [{ name: "scene_info", annotation: "dict" }],
      literal_values: { file_path: "" },
      x: 40,
      y: 60,
      status: "idle",
    },
    {
      id: "node_2",
      label: "create_rig_mapping",
      package: "Maya",
      type: "DCC Command",
      detail: "Map skeleton joints to HumanIK definition",
      params: [{ name: "character_name", annotation: "str" }, { name: "joint_mapping", annotation: "dict" }],
      outputs: [{ name: "hik_character", annotation: "str" }],
      literal_values: { character_name: "HeroRig" },
      x: 320,
      y: 60,
      status: "idle",
    },
    {
      id: "node_3",
      label: "generate_report",
      package: "Utility",
      type: "Report",
      detail: "Compile pipeline execution report log",
      params: [{ name: "summary_text", annotation: "str" }],
      outputs: [{ name: "report_data", annotation: "dict" }],
      literal_values: { summary_text: "Auto-generated report from mobile" },
      x: 600,
      y: 60,
      status: "idle",
    },
  ],
  data_links: [
    { from_node: "node_1", from_port: "scene_info", to_node: "node_2", to_port: "character_name" },
  ],
  flow_links: [
    { from_node: "node_1", to_node: "node_2" },
    { from_node: "node_2", to_node: "node_3" },
  ],
  selectedNodeId: "node_1",
  activeAppTarget: "desktop",
  splitViewActive: false,
  draggingNodeId: null,
  dragOffsetX: 0,
  dragOffsetY: 0,
  connectingPin: null,
  catalog: [],
};

const els = {
  pairScreen: document.getElementById("pairScreen"),
  stage: document.getElementById("stage"),
  viewport: document.getElementById("viewport"),
  connectPanel: document.getElementById("connectPanel"),
  tokenInput: document.getElementById("tokenInput"),
  pairUrlInput: document.getElementById("pairUrlInput"),
  pairScanner: document.getElementById("pairScanner"),
  qrVideo: document.getElementById("qrVideo"),
  online: document.getElementById("online"),
  project: document.getElementById("project"),
  model: document.getElementById("model"),
  status: document.getElementById("status"),
  prompt: document.getElementById("prompt"),
  jobTitle: document.getElementById("jobTitle"),
  jobProvider: document.getElementById("jobProvider"),
  jobSteps: document.getElementById("jobSteps"),
  applicationsList: document.getElementById("applicationsList"),
  activeJobsList: document.getElementById("activeJobsList"),
  finishedJobsList: document.getElementById("finishedJobsList"),
  jobDetail: document.getElementById("jobDetail"),
  pipelinesList: document.getElementById("pipelinesList"),
  pipelineFilter: document.getElementById("pipelineFilter"),
  screenImage: document.getElementById("screenImage"),
  screenStatus: document.getElementById("screenStatus"),
  appTargetSelect: document.getElementById("appTargetSelect"),
  eventsList: document.getElementById("eventsList"),
  menu: document.getElementById("menu"),
  installHelp: document.getElementById("installHelp"),
  workspaceLayout: document.getElementById("workspaceLayout"),
  nodeGraphCanvas: document.getElementById("nodeGraphCanvas"),
  graphCanvasContainer: document.getElementById("graphCanvasContainer"),
  svgWireLayer: document.getElementById("svgWireLayer"),
  nodeContainer: document.getElementById("nodeContainer"),
  attributeInspector: document.getElementById("attributeInspector"),
  inspectorNodeKind: document.getElementById("inspectorNodeKind"),
  inspectorBody: document.getElementById("inspectorBody"),
  screenShareDrawer: document.getElementById("screenShareDrawer"),
  screenFrame: document.getElementById("screenFrame"),
  hudTelemetry: document.getElementById("hudTelemetry"),
  virtualCursor: document.getElementById("virtualCursor"),
  streamFpsSelect: document.getElementById("streamFpsSelect"),
  controlModeStatus: document.getElementById("controlModeStatus"),
  trackpadToggleBtn: document.getElementById("trackpadToggleBtn"),
  screenTargetBadgeText: document.getElementById("screenTargetBadgeText"),
  nodePaletteModal: document.getElementById("nodePaletteModal"),
  paletteFilter: document.getElementById("paletteFilter"),
  palettePackageFilter: document.getElementById("palettePackageFilter"),
  paletteCatalogList: document.getElementById("paletteCatalogList"),
};


function initSplashVideo() {
  const splashEl = document.getElementById("splashScreen");
  const splashVid = document.getElementById("splashVideo");
  if (!splashEl) return;

  const dismissSplash = () => {
    splashEl.classList.add("fade-out");
    setTimeout(() => { if (splashEl.parentNode) splashEl.remove(); }, 700);
  };

  if (params.has("preview")) {
    splashEl.remove();
    return;
  }

  if (splashVid && typeof splashVid.play === "function") {
    splashVid.play().catch(() => {});
    splashVid.addEventListener("ended", dismissSplash);
  } else {
    setTimeout(dismissSplash, 900);
  }
  setTimeout(dismissSplash, 2600);
}

function currentOrigin() {
  if (state.serverBase) return state.serverBase.replace(/\/+$/, "");
  if (location.protocol === "http:" || location.protocol === "https:") return location.origin;
  return "";
}

function apiUrl(path) {
  const base = currentOrigin();
  return base ? `${base}${path}` : path;
}

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function applyZoom() {
  els.stage.style.transform = `scale(${state.scale})`;
  els.stage.style.transformOrigin = "top left";
  els.viewport.style.overflow = state.scale > 1 ? "auto" : "hidden";
}

function zoomBy(factor) {
  state.scale = Math.min(Math.max(state.scale * factor, 0.6), 2.5);
  initSplashVideo();
applyZoom();
}

function zoomReset() {
  state.scale = 1;
  initSplashVideo();
applyZoom();
}

function setPaired(isPaired) {
  document.body.classList.toggle("paired", isPaired);
  els.pairScreen.hidden = isPaired;
  setPairProgress(isPaired ? "connected" : "ready");
}

function rememberWorkstation(name, connectionType) {
  const workstationName = String(name || state.workstationName || "Tech Connector workstation");
  state.workstationName = workstationName;
  state.lastConnectedAt = Date.now();
  localStorage.aiStudioWorkstationName = workstationName;
  localStorage.aiStudioLastConnectedAt = String(state.lastConnectedAt);
  const existing = readTrustedWorkstations();
  const next = [{ name: workstationName, connectionType, pairedAt: new Date().toISOString() }]
    .concat(existing.filter((item) => item?.name !== workstationName))
    .slice(0, 5);
  localStorage.aiStudioTrustedWorkstations = JSON.stringify(next);
}

function setPairProgress(step, message = "") {
  const progress = document.getElementById("pairProgress");
  if (progress) progress.dataset.state = step;
  const order = { ready: 0, discovering: 0, verifying: 1, connected: 2, error: -1 };
  const activeIndex = order[step] ?? 0;
  document.querySelectorAll("[data-pair-step]").forEach((el, index) => {
    el.classList.toggle("active", index <= activeIndex);
    el.classList.toggle("current", index === activeIndex);
  });
  if (message) {
    const help = document.getElementById("pairHelp");
    if (help) help.textContent = message;
  }
}

function showPairError(message) {
  const box = document.getElementById("pairError");
  if (!box) return;
  box.textContent = String(message || "Unable to connect. Try a new pairing code.");
  box.hidden = false;
  setPairProgress("error");
}

function clearPairError() {
  const box = document.getElementById("pairError");
  if (box) box.hidden = true;
}


function getOtpCode() {
  return Array.from(document.querySelectorAll(".otp-digit")).map((i) => i.value).join("");
}




let pendingSharePayload = { content: "", title: "", targetChannel: null };

const defaultSmartChannels = [
  { platform: "slack", target: "general", name: "#general (Slack)", icon: "💬" },
  { platform: "slack", target: "pipeline_builds", name: "#pipeline_builds (Slack)", icon: "💬" },
  { platform: "discord", target: "renders", name: "#renders (Discord)", icon: "🎮" },
  { platform: "discord", target: "maya_output", name: "#maya_output (Discord)", icon: "🎮" },
  { platform: "jira", target: "PROJ", name: "PROJ (Jira Task)", icon: "📋" },
  { platform: "jira", target: "MAYA", name: "MAYA (Jira Task)", icon: "📋" },
  { platform: "confluence", target: "DOCS", name: "DOCS (Confluence Page)", icon: "📚" },
  { platform: "docs", target: "wiki", name: "Wiki Documentation", icon: "📖" },
  { platform: "clickup", target: "TASKS", name: "TASKS (ClickUp Task)", icon: "🎯" },
];


let fetchedSmartChannels = [];

async function loadLiveSmartChannels() {
  try {
    const data = await command("list_smart_channels", {});
    if (data.ok) {
      fetchedSmartChannels = [...(data.channels || []), ...(data.users || [])];
      state.slackConnected = data.slack_connected;
      state.discordConnected = data.discord_connected;
    }
  } catch (_e) {}
  if (!fetchedSmartChannels.length) {
    fetchedSmartChannels = defaultSmartChannels;
  }
}

async function openSmartChannelPicker(content, title = "Code Snippet / Message") {
  await loadLiveSmartChannels();
  pendingSharePayload = { content, title, targetChannel: fetchedSmartChannels[0] || defaultSmartChannels[0] };
  
  const modal = document.getElementById("smartChannelPickerModal");
  const titleEl = document.getElementById("smartSnippetTitle");
  const contentEl = document.getElementById("smartSnippetContent");

  if (titleEl) titleEl.textContent = title;
  if (contentEl) contentEl.textContent = content;

  renderSmartChannelsList();
  if (modal) modal.hidden = false;
}

function renderSmartChannelsList() {
  const container = document.getElementById("smartChannelsList");
  const query = (document.getElementById("smartChannelFilter")?.value || "").toLowerCase();
  if (!container) return;

  const channelsToRender = fetchedSmartChannels.length ? fetchedSmartChannels : defaultSmartChannels;
  const filtered = channelsToRender.filter((c) => !query || (c.name || "").toLowerCase().includes(query) || (c.target || "").toLowerCase().includes(query));

  let htmlStr = "";

  if (state.slackConnected === false || state.discordConnected === false) {
    htmlStr += `<div class="security-badge bottom-space" style="font-size:11px;">
      <span>ℹ️</span>
      <div>
        <b>Messaging Integration Status:</b><br>
        ${!state.slackConnected ? 'Slack is not connected. <button data-action="connect-messaging-prompt" class="small-btn">Connect Slack</button><br>' : ''}
        ${!state.discordConnected ? 'Discord is not connected. <button data-action="connect-messaging-prompt" class="small-btn">Connect Discord</button>' : ''}
      </div>
    </div>`;
  }

  htmlStr += filtered.map((c, index) => {
    const isSelected = pendingSharePayload.targetChannel?.target === c.target && pendingSharePayload.targetChannel?.platform === c.platform;
    const icon = c.icon || (c.platform === "slack" ? "💬" : "🎮");
    return `<div class="smart-channel-pill ${isSelected ? "selected" : ""}" data-smart-channel-idx="${index}">
      <span>${icon}</span>
      <span>${escapeHtml(c.name || c.target)}</span>
    </div>`;
  }).join("") || '<div class="muted">No matching channels or users</div>';

  container.innerHTML = htmlStr;
}

async function confirmShareSmartChannel() {
  if (!pendingSharePayload.targetChannel) return;
  const { platform, target } = pendingSharePayload.targetChannel;
  const content = pendingSharePayload.content;
  const modal = document.getElementById("smartChannelPickerModal");

  const commandName = platform === "slack" ? "send_slack_notification" : "send_discord_notification";
  const payload = platform === "slack"
    ? { message: `[${pendingSharePayload.title} -> #${target}]\n${content}` }
    : { content: `[${pendingSharePayload.title} -> #${target}]\n${content}` };

  await command(commandName, payload);
  if (modal) modal.hidden = true;
  await refreshEvents();
}


async function loginWithOAuth(provider = "slack") {
  const statusEl = document.getElementById("messagingStatus");
  if (statusEl) statusEl.textContent = `Opening official 1-Click ${provider.toUpperCase()} OAuth sign-in...`;
  try {
    const res = await command("get_oauth_url", { provider });
    if (res.ok && res.oauth_url) {
      window.open(res.oauth_url, "_blank", "width=600,height=750");
      if (statusEl) statusEl.textContent = `Opened official ${provider.toUpperCase()} authorization screen. Confirm in popup window.`;
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = String(err);
  }
}

async function sendSlackMessage() {
  const url = (document.getElementById("slackWebhookInput")?.value || "").trim();
  const text = (document.getElementById("slackMessageInput")?.value || "").trim() || "Tech Connector test notification from mobile client";
  const statusEl = document.getElementById("messagingStatus");

  if (!url) {
    if (statusEl) statusEl.textContent = "Please enter a valid Slack Incoming Webhook URL.";
    return;
  }

  if (statusEl) statusEl.textContent = "Sending Slack notification...";
  try {
    const res = await command("send_slack_notification", { webhook_url: url, message: text });
    if (statusEl) statusEl.textContent = res.ok ? `Slack notification sent: ${res.message}` : `Slack error: ${res.message}`;
  } catch (err) {
    if (statusEl) statusEl.textContent = String(err);
  }
}

async function sendDiscordMessage() {
  const url = (document.getElementById("discordWebhookInput")?.value || "").trim();
  const username = (document.getElementById("discordUsernameInput")?.value || "Tech Connector").trim();
  const text = (document.getElementById("discordMessageInput")?.value || "").trim() || "Tech Connector test notification from mobile client";
  const statusEl = document.getElementById("messagingStatus");

  if (!url) {
    if (statusEl) statusEl.textContent = "Please enter a valid Discord Webhook URL.";
    return;
  }

  if (statusEl) statusEl.textContent = "Sending Discord notification...";
  try {
    const res = await command("send_discord_notification", { webhook_url: url, content: text, username });
    if (statusEl) statusEl.textContent = res.ok ? `Discord notification sent: ${res.message}` : `Discord error: ${res.message}`;
  } catch (err) {
    if (statusEl) statusEl.textContent = String(err);
  }
}

async function saveMessagingSettings() {
  const slackUrl = (document.getElementById("slackWebhookInput")?.value || "").trim();
  const discordUrl = (document.getElementById("discordWebhookInput")?.value || "").trim();
  const discordUser = (document.getElementById("discordUsernameInput")?.value || "Tech Connector").trim();
  const statusEl = document.getElementById("messagingStatus");

  if (statusEl) statusEl.textContent = "Saving Webhook settings...";
  const res = await command("save_messaging_settings", {
    slack_webhook_url: slackUrl,
    discord_webhook_url: discordUrl,
    notify_slack_enabled: Boolean(slackUrl),
    notify_discord_enabled: Boolean(discordUrl),
    discord_username: discordUser,
  });
  if (statusEl) statusEl.textContent = res.message || "Saved.";
}

async function loadMessagingSettings() {
  try {
    const data = await command("get_messaging_settings", {});
    if (data.ok) {
      if (document.getElementById("slackWebhookInput")) document.getElementById("slackWebhookInput").value = data.slack_webhook_url || "";
      if (document.getElementById("discordWebhookInput")) document.getElementById("discordWebhookInput").value = data.discord_webhook_url || "";
      if (document.getElementById("discordUsernameInput")) document.getElementById("discordUsernameInput").value = data.discord_username || "Tech Connector";
    }
  } catch (_e) {}
}

async function sendRemote2FA() {
  const email = (document.getElementById("remoteEmailInput")?.value || "").trim();
  const phone = (document.getElementById("remotePhoneInput")?.value || "").trim();
  const authMethod = document.getElementById("remoteAuthMethod")?.value || "email";
  const statusEl = document.getElementById("remoteRegStatus");

  if (!email && !phone) {
    if (statusEl) statusEl.textContent = "Please enter your Email address or Phone number.";
    return;
  }

  if (email) localStorage.aiStudioUserEmail = email;
  if (phone) localStorage.aiStudioUserPhone = phone;

  if (statusEl) statusEl.textContent = `Dispatching 2FA security code via ${authMethod.toUpperCase()}...`;
  try {
    const res = await command("register_remote_user", { email, phone, auth_method: authMethod });
    if (res.ok) {
      if (statusEl) statusEl.textContent = res.message || "2FA code sent!";
      switchPairTab("2fa");
      const p2faStatus = document.getElementById("twoFactorStatus");
      if (p2faStatus) p2faStatus.textContent = `Security code sent to ${res.recipient}. Enter the 6-digit PIN below:`;
    } else {
      if (statusEl) statusEl.textContent = res.error || "Failed to dispatch 2FA code.";
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = String(err);
  }
}

async function verify2FAPIN() {
  const otpCode = getOtpCode();
  const statusEl = document.getElementById("twoFactorStatus");
  if (otpCode.length < 6) {
    if (statusEl) statusEl.textContent = "Please enter all 6 digits of your 2FA security code.";
    return;
  }
  if (statusEl) statusEl.textContent = "Verifying 2FA PIN...";
  try {
    const result = await command("verify_2fa_pin", { pin: otpCode, token: state.token });
    if (result.ok) {
      if (statusEl) statusEl.textContent = "2FA verified! Connecting to workstation...";
      setPaired(true);
      loadMessagingSettings(); refreshAll();
    } else {
      if (statusEl) statusEl.textContent = result.error || "Verification failed.";
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = String(err);
  }
}

async function request2FAPIN() {
  const statusEl = document.getElementById("twoFactorStatus");
  if (statusEl) statusEl.textContent = "Requesting new 2FA PIN on workstation...";
  const res = await command("generate_2fa_pin", {});
  if (res.ok && statusEl) {
    statusEl.textContent = `New 2FA code generated on PC screen! (Expires in ${res.expires_in}s)`;
  }
}

function switchPairTab(tabName) {
  document.querySelectorAll(".pair-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
    btn.setAttribute("aria-selected", btn.dataset.tab === tabName ? "true" : "false");
  });
  document.getElementById("tabQR").hidden = tabName !== "qr";
  document.getElementById("tabAutoDetect").hidden = tabName !== "autodetect";
  document.getElementById("tabManual").hidden = tabName !== "manual";
  const p2fa = document.getElementById("twoFactorPanel"); if (p2fa) p2fa.hidden = tabName !== "2fa";
  const preg = document.getElementById("tabRemoteReg"); if (preg) preg.hidden = tabName !== "remote-reg";
  clearPairError();
}

function stopPairingCamera() {
  if (state.pairingStream) {
    state.pairingStream.getTracks().forEach((track) => track.stop());
    state.pairingStream = null;
  }
  if (els.qrVideo) els.qrVideo.srcObject = null;
}

async function startPairing() {
  clearPairError();
  const help = document.getElementById("pairHelp");
  els.pairScanner.hidden = false;
  setPairProgress("discovering", "Opening camera…");

  if (!navigator.mediaDevices?.getUserMedia) {
    if (help) help.textContent = "Camera access is unavailable. Open Android Settings → Apps → Tech Connector → Permissions and allow Camera.";
    showPairError("This device did not provide camera access to Tech Connector.");
    return;
  }

  try {
    let detector = null;
    if ("BarcodeDetector" in window) {
      try {
        const supported = await BarcodeDetector.getSupportedFormats();
        if (supported.includes("qr_code")) detector = new BarcodeDetector({ formats: ["qr_code"] });
      } catch (_error) {}
    }
    if (!detector && typeof window.jsQR !== "function") {
      throw new Error("The QR decoder could not be loaded. Check the phone’s internet connection and try again.");
    }
    state.pairingStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
    els.qrVideo.srcObject = state.pairingStream;
    els.qrVideo.hidden = false;
    await els.qrVideo.play();
    if (help) help.textContent = detector
      ? "Hold the workstation code inside the frame."
      : "Camera ready · hold the workstation QR code inside the frame.";
    const scanCanvas = document.createElement("canvas");
    const scanContext = scanCanvas.getContext("2d", { willReadFrequently: true });
    let lastSoftwareScan = 0;

    const scanFrame = async () => {
      if (!state.pairingStream) return;
      try {
        let value = "";
        if (detector) {
          const codes = await detector.detect(els.qrVideo);
          value = codes.find((code) => code.rawValue)?.rawValue || "";
        } else if (scanContext && els.qrVideo.readyState >= 2 && performance.now() - lastSoftwareScan >= 140) {
          lastSoftwareScan = performance.now();
          const sourceWidth = els.qrVideo.videoWidth;
          const sourceHeight = els.qrVideo.videoHeight;
          const scale = Math.min(1, 720 / Math.max(sourceWidth, sourceHeight));
          scanCanvas.width = Math.max(1, Math.round(sourceWidth * scale));
          scanCanvas.height = Math.max(1, Math.round(sourceHeight * scale));
          scanContext.drawImage(els.qrVideo, 0, 0, scanCanvas.width, scanCanvas.height);
          const frame = scanContext.getImageData(0, 0, scanCanvas.width, scanCanvas.height);
          value = window.jsQR(frame.data, frame.width, frame.height, { inversionAttempts: "attemptBoth" })?.data || "";
        }
        if (value) {
          if (help) help.textContent = "Code recognized · connecting securely…";
          stopPairingCamera();
          await savePairing(value);
          return;
        }
      } catch (_error) {}
      requestAnimationFrame(scanFrame);
    };
    requestAnimationFrame(scanFrame);
  } catch (error) {
    stopPairingCamera();
    if (help) help.textContent = "Camera access was blocked. Scan with your phone’s Camera app or paste the pairing link instead.";
    showPairError(error?.message || "Camera access is unavailable.");
  }
}

async function exchangePairingCode(pairingCode, base) {
  const serverBase = String(base || currentOrigin() || location.origin).replace(/\/+$/, "");
  if (!serverBase || !pairingCode) throw new Error("The pairing link is incomplete.");
  setPairProgress("verifying", "Authenticating this device…");
  const response = await fetch(`${serverBase}/api/pairing/exchange`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pairing_code: pairingCode }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || !result.ok || !result.token) {
    throw new Error(result.error || "This pairing link is invalid or has expired.");
  }
  state.token = result.token;
  state.serverBase = serverBase;
  state.pairingCode = "";
  localStorage.aiStudioRemoteToken = state.token;
  localStorage.aiStudioRemoteServerBase = state.serverBase;
  rememberWorkstation(result.workstation, "Local network");
  history.replaceState({}, document.title, location.pathname);
  setPairProgress("connected", `Connected to ${result.workstation || "workstation"}.`);
  setPaired(true);
  await refreshAll();
}

async function exchangeRelayPairingCode(pairingCode) {
  const relayBase = String(state.relayBase || "").replace(/\/+$/, "");
  if (!relayBase || !pairingCode) {
    throw new Error("The remote pairing link is incomplete.");
  }
  setPairProgress("verifying", "Authenticating through the secure relay…");
  const response = await fetch(`${relayBase}/pair`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pairing_code: pairingCode }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || !result.ok || !result.mobile_credential) {
    throw new Error(result?.error?.message || result.error || "Remote pairing failed or expired.");
  }
  state.relaySession = result.session_id || state.relaySession;
  state.relayToken = result.mobile_credential;
  state.token = state.relayToken;
  state.serverBase = "";
  state.relayPairingCode = "";
  localStorage.aiStudioRelayBase = relayBase;
  localStorage.aiStudioRelaySession = state.relaySession;
  localStorage.aiStudioRelayToken = state.relayToken;
  localStorage.aiStudioRelayKey = state.relayKey;
  localStorage.removeItem("aiStudioRemoteToken");
  localStorage.removeItem("aiStudioRemoteServerBase");
  rememberWorkstation(result.workstation_name, "Secure internet relay");
  history.replaceState({}, document.title, location.pathname);
  setPairProgress("connected", `Connected to ${result.workstation_name || "workstation"} through the secure relay.`);
  setPaired(true);
  await refreshAll();
}

async function autoDetectLAN() {
  const statusEl = document.getElementById("lanDetectStatus");
  const devicesEl = document.getElementById("nearbyDevices");
  if (statusEl) statusEl.textContent = "Looking for Tech Connector on this network…";
  if (devicesEl) devicesEl.innerHTML = "";
  clearPairError();
  setPairProgress("discovering");
  const protocol = location.protocol === "https:" ? "https:" : "http:";
  const candidates = [...new Set([
    currentOrigin(),
    location.hostname ? `${protocol}//${location.hostname}:8765` : "",
    `${protocol}//techconnector.local:8765`,
  ].filter(Boolean))];
  const found = [];
  await Promise.all(candidates.map(async (base) => {
    if (!base) return;
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 1600);
      const res = await fetch(`${base}/api/discovery`, { signal: controller.signal });
      clearTimeout(timer);
      const data = res.ok ? await res.json() : null;
      if (data?.service === "tech-connector") {
        found.push({ base, name: data.name || "Tech Connector workstation" });
      }
    } catch (_err) {}
  }));
  if (found.length) {
    if (statusEl) statusEl.textContent = `${found.length} workstation${found.length === 1 ? "" : "s"} found. Scan its desktop code to verify.`;
    if (devicesEl) devicesEl.innerHTML = found.map((device) => `
      <button class="nearby-device" data-action="select-nearby" data-server-base="${escapeHtml(device.base)}">
        <span class="device-icon">▰</span><span><b>${escapeHtml(device.name)}</b><small>${escapeHtml(device.base)}</small></span><span class="device-state">Verify →</span>
      </button>`).join("");
  } else {
    if (statusEl) statusEl.textContent = "No workstation responded. Make sure Mobile Second Screen is open on your desktop.";
    setPairProgress("ready");
  }
}

function unpairDevice() {
  stopPairingCamera();
  state.token = "";
  state.serverBase = "";
  localStorage.removeItem("aiStudioRemoteToken");
  localStorage.removeItem("aiStudioRemoteServerBase");
  state.relayBase = "";
  state.relaySession = "";
  state.relayToken = "";
  state.relayKey = "";
  state.relayCryptoKey = null;
  localStorage.removeItem("aiStudioRelayBase");
  localStorage.removeItem("aiStudioRelaySession");
  localStorage.removeItem("aiStudioRelayToken");
  localStorage.removeItem("aiStudioRelayKey");
  document.body.classList.remove("advanced-mobile-tools");
  setPaired(false);
}

async function savePairing(pairUrlOrToken) {
  const input = (pairUrlOrToken || "").trim();
  if (!input) return;
  clearPairError();
  try {
    if (input.startsWith("http://") || input.startsWith("https://")) {
      const url = new URL(input);
      const relayFragment = new URLSearchParams(url.hash.replace(/^#/, ""));
      const relayPair = relayFragment.get("relay_pair") || relayFragment.get("p") || url.searchParams.get("relay_pair");
      const relaySession = relayFragment.get("relay_session") || url.searchParams.get("relay_session");
      const relayBase = relayFragment.get("relay_base") || url.searchParams.get("relay_base") || (relayPair ? defaultRelayBase : "");
      const relayKey = relayFragment.get("relay_key") || relayFragment.get("k");
      if (relayPair && relayBase && relayKey) {
        state.relayBase = relayBase;
        state.relaySession = relaySession;
        state.relayKey = relayKey;
        await exchangeRelayPairingCode(relayPair);
        return;
      }
      const pairingCode = url.searchParams.get("pair");
      if (pairingCode) {
        await exchangePairingCode(pairingCode, url.origin);
        return;
      }
      const token = url.searchParams.get("token");
      if (token) state.token = token;
      state.serverBase = url.origin;
    } else {
      state.token = input;
    }
  } catch (_e) {
    state.token = input;
  }
  if (localStorage.aiStudioUserEmail && document.getElementById("remoteEmailInput")) document.getElementById("remoteEmailInput").value = localStorage.aiStudioUserEmail;
if (localStorage.aiStudioUserPhone && document.getElementById("remotePhoneInput")) document.getElementById("remotePhoneInput").value = localStorage.aiStudioUserPhone;
if (state.token && state.serverBase) localStorage.aiStudioRemoteToken = state.token;
  if (state.serverBase) localStorage.aiStudioRemoteServerBase = state.serverBase;
  if (els.tokenInput) els.tokenInput.value = state.token;
  if (!state.token) return;
  setPairProgress("verifying", "Checking workstation credentials…");
  try {
    const response = await fetch(`${currentOrigin()}/api/status`, { headers: { "X-AI-Studio-Token": state.token } });
    if (!response.ok) throw new Error("The workstation rejected this credential.");
    setPaired(true);
    loadMessagingSettings(); await refreshAll();
  } catch (error) {
    state.token = "";
    localStorage.removeItem("aiStudioRemoteToken");
    showPairError(error?.message || "Unable to reach that workstation.");
  }
}

async function api(path, options = {}) {
  if (state.relayBase && state.relaySession && state.relayToken) {
    return relayApi(path, options);
  }
  const headers = Object.assign({
    "X-AI-Studio-Token": state.token,
    "X-AI-Studio-Language": currentLang,
  }, options.headers || {});
  
  if (options.body && typeof options.body === "object" && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }

  const response = await fetch(apiUrl(path), Object.assign({}, options, { headers }));
  if (response.status === 401) {
    setPaired(false);
    throw new Error("Invalid or missing connection token");
  }
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(`API error (${response.status}): ${text}`);
  }
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return response.json();
  }
  return response.text();
}

async function relayApi(path, options = {}) {
  const relayBase = state.relayBase.replace(/\/+$/, "");
  const headers = { Authorization: `Bearer ${state.relayToken}`, "Content-Type": "application/json" };
  let body = options.body ?? null;
  if (typeof body === "string") {
    try { body = JSON.parse(body); } catch (_error) {}
  }
  const encryptedRequest = await encryptRelayPayload({
    method: String(options.method || "GET").toUpperCase(),
    path,
    headers: { "X-AI-Studio-Language": currentLang },
    body,
  });
  const queued = await fetch(`${relayBase}/sessions/${encodeURIComponent(state.relaySession)}/requests`, {
    method: "POST",
    headers,
    body: JSON.stringify(encryptedRequest),
  });
  const queuedData = await queued.json().catch(() => ({}));
  if (!queued.ok || !queuedData.request_id) {
    throw new Error(queuedData?.error?.message || queuedData.error || "The remote workstation is unavailable.");
  }
  const responseUrl = `${relayBase}/sessions/${encodeURIComponent(state.relaySession)}/responses/${encodeURIComponent(queuedData.request_id)}?wait=20`;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const polled = await fetch(responseUrl, { headers: { Authorization: `Bearer ${state.relayToken}` } });
    const envelope = await polled.json().catch(() => ({}));
    if (!polled.ok) throw new Error(envelope?.error?.message || envelope.error || "Remote relay request failed.");
    if (envelope.pending) continue;
    const response = await decryptRelayPayload(envelope.response || {});
    if (Number(response.status || 500) >= 400) {
      throw new Error(response.body?.error || `Remote API error (${response.status || 500})`);
    }
    if (String(response.content_type || "").startsWith("image/")) {
      return `data:${response.content_type};base64,${response.body || ""}`;
    }
    return response.body;
  }
  throw new Error("The workstation did not respond before the relay timeout.");
}

function decodeBase64Url(value) {
  const normalized = String(value || "").replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(normalized + "=".repeat((4 - (normalized.length % 4)) % 4));
  return Uint8Array.from(binary, (character) => character.charCodeAt(0));
}

function encodeBase64Url(value) {
  let binary = "";
  const bytes = value instanceof Uint8Array ? value : new Uint8Array(value);
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function relayEncryptionKey() {
  if (!state.relayKey) throw new Error("The secure pairing key is missing. Scan a new QR code.");
  if (!state.relayCryptoKey) {
    state.relayCryptoKey = await crypto.subtle.importKey(
      "raw", decodeBase64Url(state.relayKey), { name: "AES-GCM" }, false, ["encrypt", "decrypt"],
    );
  }
  return state.relayCryptoKey;
}

async function encryptRelayPayload(payload) {
  const nonce = crypto.getRandomValues(new Uint8Array(12));
  const plaintext = new TextEncoder().encode(JSON.stringify(payload));
  const ciphertext = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv: nonce }, await relayEncryptionKey(), plaintext,
  );
  return { nonce: encodeBase64Url(nonce), ciphertext: encodeBase64Url(ciphertext) };
}

async function decryptRelayPayload(envelope) {
  try {
    const plaintext = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: decodeBase64Url(envelope.nonce) },
      await relayEncryptionKey(),
      decodeBase64Url(envelope.ciphertext),
    );
    const payload = JSON.parse(new TextDecoder().decode(plaintext));
    if (!payload || typeof payload !== "object") throw new Error("invalid payload");
    return payload;
  } catch (_error) {
    throw new Error("The remote response could not be authenticated. Pair this device again.");
  }
}

async function command(name, payload = {}) {
  return api("/api/command", {
    method: "POST",
    body: { command: name, payload: Object.assign({ language: currentLang }, payload || {}) },
  });
}

function renderNodeGraph() {
  if (!els.nodeContainer || !els.svgWireLayer) return;

  els.nodeContainer.innerHTML = graphState.nodes.map((node) => {
    const isSelected = node.id === graphState.selectedNodeId;
    const pkg = escapeHtml(node.package || node.host || "Utility");
    const statusClass = node.status || "idle";
    
    const paramsHtml = (node.params || []).map((p) => {
      const pName = escapeHtml(p.name);
      const pAnn = escapeHtml(p.annotation || "Any");
      return `<div class="node-port-row">
        <span class="port-pin data" data-pin-type="in" data-node-id="${node.id}" data-port-name="${pName}" title="Input: ${pAnn}"></span>
        <span>${pName} <span class="muted">:${pAnn}</span></span>
      </div>`;
    }).join("");

    const outputsHtml = (node.outputs || []).map((o) => {
      const oName = escapeHtml(o.name);
      const oAnn = escapeHtml(o.annotation || "Any");
      return `<div class="node-port-row">
        <span>${oName} <span class="muted">:${oAnn}</span></span>
        <span class="port-pin data" data-pin-type="out" data-node-id="${node.id}" data-port-name="${oName}" title="Output: ${oAnn}"></span>
      </div>`;
    }).join("");

    return `<div class="node-card-visual ${isSelected ? "selected" : ""} ${statusClass}" 
                 id="${node.id}" 
                 style="left:${node.x}px; top:${node.y}px;"
                 data-node-card="${node.id}">
      <div class="node-header" data-drag-handle="${node.id}">
        <span class="pkg-badge pkg-${pkg.toLowerCase()}">${pkg}</span>
        <span class="node-title">${escapeHtml(node.label)}</span>
      </div>
      <div class="node-body">
        <div class="node-ports-column inputs">
          <div class="node-port-row">
            <span class="port-pin flow" data-pin-type="flow-in" data-node-id="${node.id}" title="Flow In"></span>
            <span class="muted small">in</span>
          </div>
          ${paramsHtml}
        </div>
        <div class="node-ports-column outputs">
          <div class="node-port-row">
            <span class="muted small">out</span>
            <span class="port-pin flow" data-pin-type="flow-out" data-node-id="${node.id}" title="Flow Out"></span>
          </div>
          ${outputsHtml}
        </div>
      </div>
    </div>`;
  }).join("");

  renderGraphWires();
  renderInspector();
}

function renderGraphWires() {
  if (!els.svgWireLayer || !els.graphCanvasContainer) return;
  const paths = [];

  graphState.flow_links.forEach((link) => {
    const fromEl = document.querySelector(`[data-node-id="${link.from_node}"][data-pin-type="flow-out"]`);
    const toEl = document.querySelector(`[data-node-id="${link.to_node}"][data-pin-type="flow-in"]`);
    if (fromEl && toEl) {
      const p1 = getPinCenter(fromEl);
      const p2 = getPinCenter(toEl);
      paths.push(`<path class="wire-flow" d="${bezierPath(p1.x, p1.y, p2.x, p2.y)}"/>`);
    }
  });

  graphState.data_links.forEach((link) => {
    const fromEl = document.querySelector(`[data-node-id="${link.from_node}"][data-port-name="${link.from_port}"][data-pin-type="out"]`);
    const toEl = document.querySelector(`[data-node-id="${link.to_node}"][data-port-name="${link.to_port}"][data-pin-type="in"]`);
    if (fromEl && toEl) {
      const p1 = getPinCenter(fromEl);
      const p2 = getPinCenter(toEl);
      paths.push(`<path class="wire-data" d="${bezierPath(p1.x, p1.y, p2.x, p2.y)}"/>`);
    }
  });

  if (graphState.connectingPin && graphState.tempWireEnd) {
    const p1 = graphState.connectingPin;
    const p2 = graphState.tempWireEnd;
    const isFlow = p1.is_flow;
    paths.push(`<path class="${isFlow ? "wire-flow" : "wire-data"}" d="${bezierPath(p1.x, p1.y, p2.x, p2.y)}"/>`);
  }

  els.svgWireLayer.innerHTML = `
    <defs>
      <marker id="arrowData" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 0 L 10 5 L 0 10 z" fill="#16f26a"/>
      </marker>
      <marker id="arrowFlow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 0 L 10 5 L 0 10 z" fill="#1e9bff"/>
      </marker>
    </defs>
    ${paths.join("")}
  `;
}

function bezierPath(x1, y1, x2, y2) {
  const dx = Math.abs(x2 - x1) * 0.5;
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

function getPinCenter(element) {
  const rect = element.getBoundingClientRect();
  const containerRect = els.graphCanvasContainer.getBoundingClientRect();
  return {
    x: (rect.left - containerRect.left + rect.width / 2) / state.scale,
    y: (rect.top - containerRect.top + rect.height / 2) / state.scale,
  };
}

function renderInspector() {
  if (!els.inspectorBody) return;
  const node = graphState.nodes.find((n) => n.id === graphState.selectedNodeId);
  if (!node) {
    els.inspectorNodeKind.textContent = "Select a node";
    els.inspectorBody.innerHTML = '<div class="muted center-text">Tap any node on the graph canvas to inspect attributes.</div>';
    return;
  }

  els.inspectorNodeKind.textContent = `${node.package || node.host || "Utility"} • ${node.type || "DCC Command"}`;
  
  const literals = node.literal_values || {};
  const paramsHtml = (node.params || []).map((param) => {
    const pName = escapeHtml(param.name);
    const pAnn = escapeHtml(param.annotation || "Any");
    const val = escapeHtml(literals[param.name] ?? "");
    return `<div class="inspector-field">
      <label>${pName} <span class="muted">(${pAnn})</span></label>
      <input value="${val}" data-inspector-param="${pName}" placeholder="${pAnn} value...">
    </div>`;
  }).join("") || '<div class="muted">No editable parameters</div>';

  els.inspectorBody.innerHTML = `
    <div class="inspector-form">
      <div class="inspector-field">
        <label>Node Name</label>
        <input value="${escapeHtml(node.label)}" data-inspector-field="label">
      </div>
      <div class="inspector-field">
        <label>Node Type</label>
        <select data-inspector-field="type">
          ${["Inspect", "Pipeline", "DCC Command", "Validate", "Report"].map((t) => `<option value="${t}" ${node.type === t ? "selected" : ""}>${t}</option>`).join("")}
        </select>
      </div>
      <div class="inspector-field">
        <label>Description / Detail</label>
        <textarea data-inspector-field="detail">${escapeHtml(node.detail || "")}</textarea>
      </div>
      <h4>Parameter Attributes</h4>
      ${paramsHtml}
      <div class="toolbar top-space">
        <button data-action="delete-selected-node" class="bad-btn">Remove Node</button>
      </div>
    </div>
  `;
}


let pendingRemoteExecutionPayload = null;

async function requestRemoteExecutionWith2FA(payload) {
  state.require2FAForRemoteRun = localStorage.aiStudioRequire2FAForRemoteRun !== "false";
  
  if (!state.require2FAForRemoteRun) {
    // User opted out of 2FA for remote runs -> execute instantly!
    await command("execute_workflow", payload);
    return;
  }

  // 2FA is required -> store payload and show 2FA Modal
  pendingRemoteExecutionPayload = payload;
  const modal = document.getElementById("remoteRun2FAModal");
  const pipelineNameEl = document.getElementById("execPipelineName");
  const recipientEl = document.getElementById("exec2FARecipient");
  const statusEl = document.getElementById("exec2FAStatus");

  if (pipelineNameEl) pipelineNameEl.textContent = payload.pipeline_id || graphState.name;
  const recipient = localStorage.aiStudioUserEmail || localStorage.aiStudioUserPhone || "your registered workstation";
  if (recipientEl) recipientEl.textContent = `Security PIN dispatched to ${recipient}`;
  if (statusEl) statusEl.textContent = "";

  // Trigger PIN generation
  await command("generate_2fa_pin", {});
  if (modal) modal.hidden = false;
}

async function confirmRemoteRun2FA() {
  const digits = Array.from(document.querySelectorAll(".exec-otp")).map((i) => i.value).join("");
  const statusEl = document.getElementById("exec2FAStatus");
  const optOutCheck = document.getElementById("optOut2FACheckbox");

  if (digits.length < 6) {
    if (statusEl) statusEl.textContent = "Please enter the 6-digit security code.";
    return;
  }

  if (statusEl) statusEl.textContent = "Verifying code...";
  const ver = await command("verify_2fa_pin", { pin: digits, token: state.token });
  if (ver.ok) {
    if (optOutCheck && optOutCheck.checked) {
      localStorage.aiStudioRequire2FAForRemoteRun = "false";
      state.require2FAForRemoteRun = false;
      const toggle = document.getElementById("require2FAForRemoteRunToggle");
      if (toggle) toggle.checked = false;
    }
    const modal = document.getElementById("remoteRun2FAModal");
    if (modal) modal.hidden = true;

    if (pendingRemoteExecutionPayload) {
      await command("execute_workflow", pendingRemoteExecutionPayload);
      pendingRemoteExecutionPayload = null;
    }
  } else {
    if (statusEl) statusEl.textContent = ver.error || "Verification failed.";
  }
}

function closeRemoteRun2FAModal() {
  const modal = document.getElementById("remoteRun2FAModal");
  if (modal) modal.hidden = true;
  pendingRemoteExecutionPayload = null;
}

async function runGraphRemotely() {
  const steps = graphState.nodes.map((node) => ({
    label: `${node.type || "Node"}: ${node.label || node.id}`,
    detail: node.detail || "",
    node_id: node.id,
    node_type: node.type || "DCC Command",
    literal_values: node.literal_values || {},
  }));
  await requestRemoteExecutionWith2FA({
    pipeline_id: graphState.pipeline_id || graphState.name,
    nodes: graphState.nodes,
    data_links: graphState.data_links,
    flow_links: graphState.flow_links,
    steps,
  });
}

async function saveGraphToWorkstation() {
  const result = await command("save_pipeline_graph", {
    pipeline_id: graphState.pipeline_id,
    name: graphState.name,
    host: graphState.host,
    goal: graphState.goal,
    nodes: graphState.nodes,
    data_links: graphState.data_links,
    flow_links: graphState.flow_links,
  });
  if (result.ok) {
    graphState.pipeline_id = result.pipeline_id || graphState.pipeline_id;
    await refreshPipelines();
  }
}

async function loadPipelineGraph(pipelineId) {
  const data = await api(`/api/pipeline-graph?pipeline_id=${encodeURIComponent(pipelineId)}`);
  if (!data.ok) return;
  graphState.pipeline_id = data.pipeline_id || pipelineId;
  graphState.name = data.name || "Loaded Pipeline";
  graphState.host = data.host || "general";
  graphState.goal = data.goal || "";
  graphState.nodes = data.nodes || [];
  graphState.data_links = data.data_links || [];
  graphState.flow_links = data.flow_links || [];
  graphState.selectedNodeId = graphState.nodes[0]?.id || "";
  renderNodeGraph();
}

function autoLayoutGraph() {
  graphState.nodes.forEach((node, index) => {
    node.x = 40 + (index % 3) * 260;
    node.y = 60 + Math.floor(index / 3) * 180;
  });
  renderNodeGraph();
}

function toggleSplitView() {
  graphState.splitViewActive = !graphState.splitViewActive;
  els.workspaceLayout.classList.toggle("split-active", graphState.splitViewActive);
  if (graphState.splitViewActive) refreshScreen(graphState.activeAppTarget);
}

async function openNodePalette() {
  els.nodePaletteModal.hidden = false;
  const data = await api("/api/node-catalog");
  graphState.catalog = data.catalog || [];
  renderCatalogList();
}

function renderCatalogList() {
  const query = (els.paletteFilter.value || "").toLowerCase();
  const pkgFilter = els.palettePackageFilter.value || "all";
  let items = graphState.catalog;
  if (query) {
    items = items.filter((item) => item.name.toLowerCase().includes(query) || item.detail.toLowerCase().includes(query));
  }
  if (pkgFilter !== "all") {
    items = items.filter((item) => (item.package || "").toLowerCase() === pkgFilter.toLowerCase());
  }
  els.paletteCatalogList.innerHTML = items.map((item, index) => {
    const pkg = escapeHtml(item.package || "Utility");
    return `<div class="row">
      <b>[${pkg}] ${escapeHtml(item.name)}</b> <span class="pill">${escapeHtml(item.type)}</span>
      <div>${escapeHtml(item.detail)}</div>
      <div class="toolbar top-space">
        <button data-add-catalog-item="${index}">Add to Graph</button>
      </div>
    </div>`;
  }).join("") || '<div class="muted">No matching nodes in catalog</div>';
}

function addCatalogItemToGraph(item) {
  const count = graphState.nodes.length + 1;
  const newNode = {
    id: `node_${Date.now()}_${count}`,
    label: item.name,
    package: item.package || "Utility",
    type: item.type || "DCC Command",
    detail: item.detail || "",
    params: item.params || [],
    outputs: item.outputs || [{ name: "result", annotation: "Any" }],
    literal_values: {},
    x: 60 + (graphState.nodes.length % 3) * 260,
    y: 60 + Math.floor(graphState.nodes.length / 3) * 180,
    status: "idle",
  };
  graphState.nodes.push(newNode);
  graphState.selectedNodeId = newNode.id;
  els.nodePaletteModal.hidden = true;
  renderNodeGraph();
}

function companionText(value, fallback = "") {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function friendlyCommand(value) {
  return companionText(value, "Tech Connector job")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function relativeTime(value) {
  const timestamp = typeof value === "number" ? value : Date.parse(value || "");
  if (!Number.isFinite(timestamp)) return "Now";
  const seconds = Math.max(0, Math.round((Date.now() - timestamp) / 1000));
  if (seconds < 45) return "Now";
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`;
  return `${Math.round(seconds / 86400)}d`;
}

function eventTone(event) {
  const severity = String(event?.severity || "").toLowerCase();
  const type = String(event?.event_type || "").toLowerCase();
  if (severity === "error" || type.includes("fail")) return "error";
  if (severity === "warning" || type.includes("warning") || type.includes("confirmation")) return "warn";
  if (type.includes("complete") || type.includes("connected")) return "success";
  return "";
}

function renderCompanionEvent(event) {
  const tone = eventTone(event);
  const icon = tone === "error" ? "!" : tone === "warn" ? "◇" : tone === "success" ? "✓" : "↗";
  return `<div class="companion-list-item">
    <span class="list-item-icon ${tone}">${icon}</span>
    <span class="list-item-copy"><b>${escapeHtml(friendlyCommand(event.event_type || "Update"))}</b><span>${escapeHtml(event.message || "Workstation activity")}</span></span>
    <span class="list-item-time">${relativeTime(event.created_at || event.timestamp)}</span>
  </div>`;
}

function allCompanionJobs() {
  return [...state.activeJobs, ...state.finishedJobs]
    .filter((job, index, list) => list.findIndex((other) => other.job_id === job.job_id) === index)
    .sort((a, b) => Date.parse(b.updated_at || b.created_at || 0) - Date.parse(a.updated_at || a.created_at || 0));
}

function renderCompanionJob(job) {
  const status = companionText(job.status, "queued").toLowerCase();
  const progress = Math.max(0, Math.min(100, Number(job.progress || (status === "completed" ? 100 : 0))));
  const canCancel = !["completed", "failed", "cancelled", "rollback_available"].includes(status);
  const isBatch = job.command === "project_batch_plan";
  const canPause = isBatch && ["queued", "launching_application", "connecting", "executing"].includes(status);
  const canResume = isBatch && status === "paused";
  const canApprove = isBatch && status === "awaiting_confirmation";
  const canRetry = isBatch && status === "failed" && Number(job.result?.failed_count || 0) > 0;
  const batchIsActive = isBatch && ["queued", "launching_application", "connecting", "executing", "pausing", "paused", "resuming"].includes(status);
  const completedItems = new Map((job.result?.items || []).map((item) => [item.file_id, item.status]));
  const pendingFiles = batchIsActive
    ? (job.payload?.preflight?.files || []).filter((file) => !["queued", "completed", "failed", "skipped"].includes(completedItems.get(file.file_id))).slice(0, 5)
    : [];
  const batchFiles = pendingFiles.length ? `<div class="batch-job-files">${pendingFiles.map((file) => `<div><span>${escapeHtml(file.name)}</span><button data-action="skip-project-batch-file" data-job-id="${escapeHtml(job.job_id)}" data-file-id="${escapeHtml(file.file_id)}">Skip</button></div>`).join("")}</div>` : "";
  const actions = [
    canApprove ? `<button class="primary" data-action="approve-project-batch" data-job-id="${escapeHtml(job.job_id)}">Approve &amp; run</button>` : "",
    canPause ? `<button data-action="pause-project-batch" data-job-id="${escapeHtml(job.job_id)}">Pause safely</button>` : "",
    canResume ? `<button class="primary" data-action="resume-project-batch" data-job-id="${escapeHtml(job.job_id)}">Resume</button>` : "",
    canRetry ? `<button class="primary" data-action="retry-project-batch" data-job-id="${escapeHtml(job.job_id)}">Retry failed</button>` : "",
    canCancel ? `<button class="danger" data-action="cancel-companion-job" data-job-id="${escapeHtml(job.job_id)}">Cancel job</button>` : "",
  ].filter(Boolean).join("");
  return `<article class="companion-job">
    <div class="job-topline"><div><b>${escapeHtml(friendlyCommand(job.title || job.command))}</b><small>${escapeHtml(job.current_step || "Waiting for workstation")}</small></div><span class="job-status ${escapeHtml(status)}">${escapeHtml(status.replace(/_/g, " "))}</span></div>
    <div class="job-progress"><i style="width:${progress}%"></i></div>
    <div class="job-meta"><span>${progress}%</span><span>${relativeTime(job.updated_at || job.created_at)}</span></div>
    ${batchFiles}
    ${actions ? `<div class="job-actions">${actions}</div>` : ""}
  </article>`;
}

async function runProjectBatchAction(commandName, jobId, payload = {}) {
  try {
    const result = await command(commandName, { job_id: jobId, ...payload });
    if (!result?.ok) window.alert(result?.error || "The workstation could not update this batch.");
    await refreshAll();
  } catch (error) {
    window.alert(error?.message || "The workstation could not update this batch.");
  }
}

function readTrustedWorkstations() {
  try {
    const parsed = JSON.parse(localStorage.aiStudioTrustedWorkstations || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch (_error) {
    return [];
  }
}

function formatFileSize(bytes) {
  const value = Math.max(0, Number(bytes || 0));
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10240 ? 1 : 0)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

function libraryFileGlyph(file) {
  const app = String(file?.application || "");
  if (app === "image") return "▧";
  if (app === "unreal" || app === "unity") return "◆";
  if (["maya", "blender", "motionbuilder", "houdini"].includes(app)) return "◫";
  return "◧";
}

async function loadProjectLibrary(options = {}) {
  const library = state.projectLibrary;
  const statusEl = document.getElementById("libraryIndexStatus");
  if (statusEl) statusEl.textContent = "Loading approved project files…";
  if (Object.prototype.hasOwnProperty.call(options, "folder")) library.folder = options.folder || "";
  if (Object.prototype.hasOwnProperty.call(options, "query")) library.query = options.query || "";
  try {
    const result = await command("browse_project_library", {
      root_id: library.rootId,
      folder: library.folder,
      query: library.query,
      kind: library.kind,
      limit: 250,
    });
    if (!result?.ok) throw new Error(result?.error || "Project Library is unavailable.");
    library.roots = result.roots || [];
    library.rootId = result.root_id || library.rootId;
    library.folder = result.folder || "";
    library.folders = result.folders || [];
    library.files = result.files || [];
    library.status = result.status || {};
    library.loaded = true;
    renderProjectLibrary();
    await loadProjectLibraryPipelines();
  } catch (error) {
    if (statusEl) statusEl.textContent = error?.message || "Unable to load project files.";
    const list = document.getElementById("projectLibraryList");
    if (list) list.innerHTML = '<div class="companion-empty companion-card"><span class="empty-orbit">!</span><strong>Library unavailable</strong><small>Reconnect to your workstation and try again.</small></div>';
  }
}

async function loadProjectLibraryPipelines() {
  const library = state.projectLibrary;
  if (params.get("preview") === "companion") {
    renderProjectLibraryPipelines();
    return;
  }
  try {
    const result = await command("list_project_library_pipelines", {
      file_ids: Array.from(library.selectedFileIds),
    });
    library.pipelines = result?.pipelines || [];
    renderProjectLibraryPipelines();
  } catch (_error) {
    library.pipelines = [];
    renderProjectLibraryPipelines();
  }
}

function renderProjectLibraryPipelines() {
  const select = document.getElementById("libraryPipelineSelect");
  if (!select) return;
  const previous = select.value;
  const pipelines = state.projectLibrary.pipelines || [];
  select.innerHTML = '<option value="">Choose a saved pipeline</option>' + pipelines.map((pipeline) => {
    const compatible = pipeline.compatible !== false;
    const suffix = compatible ? "" : ` — incompatible (${pipeline.blocker_count || 1})`;
    return `<option value="${escapeHtml(pipeline.id)}" ${compatible ? "" : "disabled"}>${escapeHtml(pipeline.name)} · ${escapeHtml(pipeline.host || "general")}${escapeHtml(suffix)}</option>`;
  }).join("");
  if (pipelines.some((pipeline) => pipeline.id === previous && pipeline.compatible !== false)) select.value = previous;
}

function renderProjectLibrary() {
  const library = state.projectLibrary;
  const rootSelect = document.getElementById("libraryRootSelect");
  if (rootSelect) {
    rootSelect.innerHTML = library.roots.length
      ? library.roots.map((root) => `<option value="${escapeHtml(root.root_id)}">${escapeHtml(root.name)}</option>`).join("")
      : '<option value="">No approved project roots</option>';
    rootSelect.value = library.rootId;
  }
  const search = document.getElementById("librarySearchInput");
  if (search && document.activeElement !== search) search.value = library.query;
  const indexStatus = document.getElementById("libraryIndexStatus");
  if (indexStatus) {
    const count = Number(library.status?.file_count || 0);
    indexStatus.textContent = library.status?.scan_running
      ? "Index update is running on the workstation…"
      : `${count.toLocaleString()} approved files · index version ${library.status?.version || 0}`;
  }
  const breadcrumb = document.getElementById("libraryBreadcrumb");
  if (breadcrumb) {
    const parts = library.folder ? library.folder.split("/") : [];
    let accumulated = "";
    const crumbs = [`<button data-action="open-library-folder" data-folder="">Project</button>`];
    parts.forEach((part) => {
      accumulated = [accumulated, part].filter(Boolean).join("/");
      crumbs.push(`<span>›</span><button data-action="open-library-folder" data-folder="${escapeHtml(accumulated)}">${escapeHtml(part)}</button>`);
    });
    breadcrumb.innerHTML = crumbs.join("");
  }
  const list = document.getElementById("projectLibraryList");
  if (list) {
    const folders = library.folders.map((folder) => `<button class="library-folder" data-action="open-library-folder" data-folder="${escapeHtml(folder.folder)}"><span>□</span><span class="library-file-copy"><b>${escapeHtml(folder.name)}</b><small>Folder</small></span><span>→</span></button>`).join("");
    const files = library.files.map((file) => {
      const selected = library.selectedFileIds.has(file.file_id);
      return `<div class="library-file ${selected ? "selected" : ""}">
        <span>${libraryFileGlyph(file)}</span>
        <span class="library-file-copy"><b>${escapeHtml(file.name)}</b><small>${escapeHtml(file.file_type)} · ${formatFileSize(file.size)} · ${relativeTime(file.modified_at)}</small></span>
        <span class="library-file-actions">
          ${file.openable ? `<button data-action="open-library-file" data-file-id="${escapeHtml(file.file_id)}" data-file-name="${escapeHtml(file.name)}">Open</button>` : ""}
          <button class="library-select-indicator" data-action="toggle-library-file" data-file-id="${escapeHtml(file.file_id)}" aria-label="${selected ? "Remove from" : "Add to"} batch">${selected ? "✓" : "+"}</button>
        </span>
      </div>`;
    }).join("");
    list.innerHTML = folders + files || '<div class="companion-empty companion-card"><span class="empty-orbit">◇</span><strong>No matching project files</strong><small>Try another folder, filter, or refresh the index.</small></div>';
  }
  const selectedCount = library.selectedFileIds.size;
  const builder = document.getElementById("batchBuilder");
  if (builder) builder.hidden = selectedCount === 0;
  const count = document.getElementById("batchSelectionCount");
  if (count) count.textContent = String(selectedCount);
}

async function toggleLibraryFile(fileId) {
  const selected = state.projectLibrary.selectedFileIds;
  if (selected.has(fileId)) selected.delete(fileId); else selected.add(fileId);
  state.projectLibrary.preflight = null;
  const preflight = document.getElementById("batchPreflight");
  if (preflight) preflight.hidden = true;
  renderProjectLibrary();
  await loadProjectLibraryPipelines();
}

async function requestProjectIndex(full) {
  if (full && !window.confirm("Rebuild the complete index for every desktop-approved project root? The existing index stays available until the rebuild completes.")) return;
  const status = document.getElementById("libraryIndexStatus");
  if (status) status.textContent = full ? "Queueing full index rebuild…" : "Queueing incremental index refresh…";
  try {
    const result = await command("refresh_project_library_index", { full });
    if (!result?.ok) throw new Error(result?.error || "Unable to start indexing.");
    if (status) status.textContent = `${full ? "Full rebuild" : "Index refresh"} queued. Follow progress in Jobs.`;
    await refreshAll();
  } catch (error) {
    if (status) status.textContent = error?.message || "Unable to update the index.";
  }
}

async function openProjectLibraryFile(fileId, fileName) {
  if (!window.confirm(`Open ${fileName || "this project file"} on your workstation?`)) return;
  const status = document.getElementById("libraryIndexStatus");
  if (status) status.textContent = `Opening ${fileName || "project file"}…`;
  try {
    const result = await command("open_project_file", { file_id: fileId });
    if (!result?.ok) throw new Error(result?.error || "The workstation could not open this file.");
    if (status) status.textContent = `${fileName || "Project file"} opened on the workstation.`;
  } catch (error) {
    if (status) status.textContent = error?.message || "Unable to open the project file.";
  }
}

function renderBatchPreflight(result) {
  const panel = document.getElementById("batchPreflight");
  const content = document.getElementById("batchPreflightContent");
  const save = document.getElementById("saveBatchPlanButton");
  if (!panel || !content || !save) return;
  const blockers = result?.blockers || [];
  const warnings = result?.warnings || [];
  panel.hidden = false;
  save.hidden = !result?.ready;
  content.innerHTML = `
    <p class="${result?.ready ? "preflight-ready" : "preflight-message blocker"}">${result?.ready ? "Ready for desktop approval" : "This batch needs attention"}</p>
    <div class="preflight-summary"><div><strong>${Number(result?.file_count || 0)}</strong><span>FILES</span></div><div><strong>${escapeHtml(result?.pipeline?.host || "—")}</strong><span>HOST</span></div><div><strong>${Number(result?.estimated_steps || 0)}</strong><span>STEPS</span></div></div>
    ${blockers.map((message) => `<p class="preflight-message blocker">${escapeHtml(message)}</p>`).join("")}
    ${warnings.map((message) => `<p class="preflight-message">${escapeHtml(message)}</p>`).join("")}
  `;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function preflightProjectBatch() {
  const pipelineId = document.getElementById("libraryPipelineSelect")?.value || "";
  const fileIds = Array.from(state.projectLibrary.selectedFileIds);
  if (!pipelineId) {
    renderBatchPreflight({ ready: false, blockers: ["Choose a compatible saved pipeline."], file_count: fileIds.length });
    return;
  }
  try {
    const result = await command("preflight_project_batch", { file_ids: fileIds, pipeline_id: pipelineId });
    state.projectLibrary.preflight = result;
    renderBatchPreflight(result);
  } catch (error) {
    renderBatchPreflight({ ready: false, blockers: [error?.message || "Unable to preflight this batch."], file_count: fileIds.length });
  }
}

async function saveProjectBatchPlan() {
  const pipelineId = document.getElementById("libraryPipelineSelect")?.value || "";
  const fileIds = Array.from(state.projectLibrary.selectedFileIds);
  try {
    const result = await command("create_project_batch_plan", { file_ids: fileIds, pipeline_id: pipelineId });
    if (!result?.ok || !result?.ready) {
      renderBatchPreflight(result || { ready: false, blockers: ["The batch is not ready."] });
      return;
    }
    state.projectLibrary.selectedFileIds.clear();
    renderProjectLibrary();
    await refreshAll();
    showCompanionView("jobs");
  } catch (error) {
    renderBatchPreflight({ ready: false, blockers: [error?.message || "Unable to save the batch plan."], file_count: fileIds.length });
  }
}

function renderCompanion() {
  const status = state.status || {};
  const desktop = status.desktop || {};
  const activeTool = companionText(desktop.live_process || desktop.active_tab || desktop.active_editor_tab, "Tech Connector");
  const projectPath = companionText(status.active_project || status.project, "No project open");
  const projectName = projectPath.split(/[\\/]/).filter(Boolean).pop() || projectPath;
  const workstationName = companionText(state.workstationName, "Tech Connector workstation");
  const attentionJobs = allCompanionJobs().filter((job) => ["awaiting_confirmation", "failed", "rollback_available"].includes(String(job.status)));
  const attentionEvents = state.events.filter((event) => ["warn", "error", "warning"].includes(String(event.severity).toLowerCase()));
  const attentionCount = attentionJobs.length + attentionEvents.length;
  const setText = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };

  const connection = document.getElementById("companionConnection");
  if (connection) {
    connection.classList.toggle("online", state.connected);
    connection.classList.toggle("offline", !state.connected);
    const label = connection.querySelector("span");
    if (label) label.textContent = state.connected ? "Connected" : "Reconnecting";
  }
  setText("companionWorkstation", workstationName);
  setText("companionConnectionDetail", state.connected
    ? (state.relayBase ? "Available over any internet connection" : "Connected on the local network")
    : `Last seen ${relativeTime(state.lastConnectedAt)}`);
  setText("companionProject", projectName);
  setText("companionTool", activeTool);
  setText("companionActiveCount", String(state.activeJobs.length));
  setText("companionAttentionCount", String(attentionCount));
  setText("companionPipelineCount", String(state.pipelines.length));
  setText("deviceWorkstationName", workstationName);
  setText("deviceLastSeen", state.connected ? "Connected now" : `Last seen ${relativeTime(state.lastConnectedAt)}`);
  setText("deviceConnectionType", state.relayBase ? "Any-network secure relay" : "Local private network");
  const currentTrusted = readTrustedWorkstations().find((item) => item.name === workstationName);
  setText("devicePairedDate", currentTrusted?.pairedAt ? new Date(currentTrusted.pairedAt).toLocaleDateString() : "This device");

  const current = state.activeJobs[0];
  const currentEl = document.getElementById("companionCurrentJob");
  if (currentEl) currentEl.outerHTML = `<div id="companionCurrentJob" class="${current ? "companion-list" : "companion-empty"}">${current ? renderCompanionJob(current) : '<span class="empty-orbit">✓</span><strong>All caught up</strong><small>No jobs are running right now.</small>'}</div>`;

  const recent = document.getElementById("companionRecentEvents");
  if (recent) recent.innerHTML = state.events.slice(-3).reverse().map(renderCompanionEvent).join("") || '<div class="companion-empty"><span class="empty-orbit">✓</span><strong>No recent activity</strong><small>Updates from your workstation will appear here.</small></div>';

  const jobs = document.getElementById("companionJobs");
  if (jobs) {
    const filtered = state.companionJobFilter === "active" ? state.activeJobs
      : state.companionJobFilter === "finished" ? state.finishedJobs : allCompanionJobs();
    jobs.innerHTML = filtered.map(renderCompanionJob).join("") || '<div class="companion-empty companion-card"><span class="empty-orbit">✓</span><strong>No jobs here</strong><small>Start a prompt or pipeline from Control.</small></div>';
  }

  const pipelines = document.getElementById("companionPipelines");
  if (pipelines) pipelines.innerHTML = state.pipelines.slice(0, 20).map((pipeline, index) => `<div class="pipeline-item"><span>▶</span><div><b>${escapeHtml(pipeline.name || "Saved pipeline")}</b><small>${escapeHtml(pipeline.goal || pipeline.host || "Tech Connector workflow")}</small></div><button data-action="run-companion-pipeline" data-pipeline-index="${index}">Run</button></div>`).join("") || '<div class="companion-empty companion-card"><span class="empty-orbit">◇</span><strong>No saved pipelines</strong><small>Create a pipeline on the desktop and it will appear here.</small></div>';

  const inbox = document.getElementById("companionInbox");
  if (inbox) inbox.innerHTML = state.events.slice().reverse().map(renderCompanionEvent).join("") || '<div class="companion-empty companion-card"><span class="empty-orbit">✓</span><strong>Inbox is clear</strong><small>Approvals and workstation alerts will appear here.</small></div>';

  const trusted = document.getElementById("trustedWorkstations");
  if (trusted) trusted.innerHTML = readTrustedWorkstations().map((item) => `<div class="companion-list-item"><span class="list-item-icon">▰</span><span class="list-item-copy"><b>${escapeHtml(item.name)}</b><span>${escapeHtml(item.connectionType || "Trusted workstation")}</span></span><span class="list-item-time">${item.pairedAt ? new Date(item.pairedAt).toLocaleDateString() : "Paired"}</span></div>`).join("") || '<div class="companion-empty companion-card"><small>No saved workstation history.</small></div>';

  const jobsBadge = document.getElementById("jobsNavBadge");
  if (jobsBadge) { jobsBadge.hidden = !state.activeJobs.length; jobsBadge.textContent = String(state.activeJobs.length); }
  const inboxBadge = document.getElementById("inboxNavBadge");
  if (inboxBadge) { inboxBadge.hidden = !attentionCount; inboxBadge.textContent = String(attentionCount); }
}

function showCompanionView(view) {
  document.body.classList.remove("advanced-mobile-tools");
  document.querySelectorAll("[data-companion-view]").forEach((panel) => {
    const active = panel.dataset.companionView === view;
    panel.hidden = !active;
    panel.classList.toggle("active", active);
  });
  document.querySelectorAll(".companion-bottom-nav [data-view]").forEach((button) => button.classList.toggle("active", button.dataset.view === view));
  window.scrollTo({ top: 0, behavior: "smooth" });
}

async function sendCompanionPrompt() {
  const input = document.getElementById("companionPrompt");
  const status = document.getElementById("companionPromptStatus");
  const prompt = String(input?.value || "").trim();
  if (!prompt) { if (status) status.textContent = "Type a request first."; return; }
  if (status) status.textContent = "Sending securely…";
  try {
    const result = await command("continue_conversation", { prompt });
    if (!result?.ok) throw new Error(result?.error || "The workstation did not accept the request.");
    if (input) input.value = "";
    if (status) status.textContent = "Sent. You can follow progress in Jobs.";
    await refreshAll();
  } catch (error) {
    if (status) status.textContent = error?.message || "Unable to reach the workstation.";
  }
}

async function refreshAll() {
  if (!state.token) {
    setPaired(false);
    return;
  }
  try {
    const status = await api("/api/status");
    state.status = status.status || {};
    state.connected = true;
    state.lastConnectedAt = Date.now();
    localStorage.aiStudioLastConnectedAt = String(state.lastConnectedAt);
    setPaired(true);
    els.online.textContent = translateStatus("Online");
    els.online.classList.add("online");
    els.project.textContent = status.status.active_project || status.status.project || "No project";
    els.model.textContent = status.status.model || "No model";
    els.status.textContent = JSON.stringify(status.status, null, 2);
    await refreshApplications();
    await refreshJobs();
    await refreshPipelines();
    await refreshEvents();
    renderCompanion();
  } catch (error) {
    state.connected = false;
    els.online.textContent = translateStatus("Offline");
    els.online.classList.remove("online");
    els.status.textContent = String(error);
    renderCompanion();
  }
}

async function refreshApplications() {
  const data = await api("/api/applications");
  state.applications = data.applications || [];
  els.applicationsList.innerHTML = state.applications.map((app, index) => `
    <div class="row">
      <b>${escapeHtml(app.name)}</b> <span class="pill">${escapeHtml(app.status)}</span>
      <div>${escapeHtml(app.id)}</div>
      <div class="toolbar top-space">
        <button data-monitor-app="${index}">Monitor</button>
        <button data-snapshot-app="${index}">Snapshot</button>
        <button data-screen-app="${index}">View Screen</button>
      </div>
    </div>
  `).join("") || '<div class="muted">No applications reported</div>';
}

const screenStreamState = {
  fps: 15,
  streamTimer: null,
  trackpadMode: false,
  cursorXPct: 0.5,
  cursorYPct: 0.5,
  isPointerDown: false,
  pointerStartX: 0,
  pointerStartY: 0,
  pressTimer: null,
  latencyMs: 0,
  frameCount: 0,
  fpsMeasured: 15,
  lastFpsCalc: Date.now(),
  inFlight: false,
};

async function refreshScreen(applicationId = graphState.activeAppTarget || "desktop") {
  if (!els.screenImage || !state.token || screenStreamState.inFlight) return;
  screenStreamState.inFlight = true;
  graphState.activeAppTarget = applicationId;
  if (els.screenTargetBadgeText) els.screenTargetBadgeText.textContent = applicationId.toUpperCase();
  
  const start = performance.now();
  const stamp = Date.now();
  const screenPath = `/api/screen.png?target=${encodeURIComponent(applicationId)}&token=${encodeURIComponent(state.token)}&t=${stamp}`;
  let imgUrl = "";
  try {
    imgUrl = state.relayBase && state.relaySession && state.relayToken
      ? await api(screenPath)
      : apiUrl(screenPath);
  } catch (_error) {
    screenStreamState.inFlight = false;
    return;
  }

  return new Promise((resolve) => {
    const tempImg = new Image();
    tempImg.onload = () => {
      els.screenImage.src = imgUrl;
      const end = performance.now();
      screenStreamState.latencyMs = Math.round(end - start);
      screenStreamState.frameCount++;
      
      const now = Date.now();
      if (now - screenStreamState.lastFpsCalc >= 1000) {
        screenStreamState.fpsMeasured = screenStreamState.frameCount;
        screenStreamState.frameCount = 0;
        screenStreamState.lastFpsCalc = now;
      }
      
      if (els.hudTelemetry) {
        els.hudTelemetry.textContent = `${screenStreamState.fpsMeasured} FPS • ${screenStreamState.latencyMs}ms`;
      }
      screenStreamState.inFlight = false;
      resolve();
    };
    tempImg.onerror = () => { screenStreamState.inFlight = false; resolve(); };
    tempImg.src = imgUrl;
  });
}

function setStreamFps(fps) {
  screenStreamState.fps = state.relayBase ? Math.min(2, Number(fps)) : Number(fps);
  if (screenStreamState.streamTimer) {
    clearInterval(screenStreamState.streamTimer);
    screenStreamState.streamTimer = null;
  }
  if (screenStreamState.fps > 0) {
    const intervalMs = Math.max(30, Math.round(1000 / screenStreamState.fps));
    screenStreamState.streamTimer = setInterval(() => {
      if (document.hidden) return;
      refreshScreen(graphState.activeAppTarget);
    }, intervalMs);
  }
}

async function sendDesktopInput(type, extras = {}) {
  try {
    await command("send_desktop_input", Object.assign({
      type,
      target: graphState.activeAppTarget,
      x_percent: screenStreamState.cursorXPct,
      y_percent: screenStreamState.cursorYPct,
    }, extras));
  } catch (_e) {}
}

function updateVirtualCursor() {
  if (!els.virtualCursor || !els.screenFrame) return;
  const rect = els.screenFrame.getBoundingClientRect();
  const px = screenStreamState.cursorXPct * rect.width;
  const py = screenStreamState.cursorYPct * rect.height;
  els.virtualCursor.style.left = `${px}px`;
  els.virtualCursor.style.top = `${py}px`;
}

function toggleTrackpadMode() {
  screenStreamState.trackpadMode = !screenStreamState.trackpadMode;
  if (els.screenFrame) els.screenFrame.classList.toggle("trackpad-active", screenStreamState.trackpadMode);
  if (els.virtualCursor) els.virtualCursor.hidden = !screenStreamState.trackpadMode;
  if (els.trackpadToggleBtn) els.trackpadToggleBtn.classList.toggle("primary-btn", screenStreamState.trackpadMode);
  if (els.controlModeStatus) {
    els.controlModeStatus.textContent = screenStreamState.trackpadMode ? "🖱️ Touchpad Trackpad Mode" : "Direct Touch Mode";
  }
  if (screenStreamState.trackpadMode) updateVirtualCursor();
}

function setupInteractiveScreenControls() {
  if (!els.screenFrame) return;

  const getImgRelPos = (evt) => {
    const rect = els.screenImage.getBoundingClientRect();
    const xPct = Math.max(0, Math.min(1, (evt.clientX - rect.left) / (rect.width || 1)));
    const yPct = Math.max(0, Math.min(1, (evt.clientY - rect.top) / (rect.height || 1)));
    return { xPct, yPct };
  };

  els.screenFrame.addEventListener("pointerdown", (evt) => {
    if (evt.target.closest(".dcc-toolbar-overlay") || evt.target.closest(".app-badge-overlay")) return;
    screenStreamState.isPointerDown = true;
    screenStreamState.pointerStartX = evt.clientX;
    screenStreamState.pointerStartY = evt.clientY;

    if (!screenStreamState.trackpadMode) {
      const pos = getImgRelPos(evt);
      screenStreamState.cursorXPct = pos.xPct;
      screenStreamState.cursorYPct = pos.yPct;
      sendDesktopInput("move");
    }

    screenStreamState.pressTimer = setTimeout(() => {
      if (screenStreamState.isPointerDown) {
        sendDesktopInput("right_click");
        screenStreamState.pressTimer = null;
      }
    }, 450);
  });

  els.screenFrame.addEventListener("pointermove", (evt) => {
    if (!screenStreamState.isPointerDown) return;

    if (screenStreamState.trackpadMode) {
      const rect = els.screenFrame.getBoundingClientRect();
      const dx = (evt.clientX - screenStreamState.pointerStartX) / (rect.width || 1);
      const dy = (evt.clientY - screenStreamState.pointerStartY) / (rect.height || 1);
      screenStreamState.pointerStartX = evt.clientX;
      screenStreamState.pointerStartY = evt.clientY;

      screenStreamState.cursorXPct = Math.max(0, Math.min(1, screenStreamState.cursorXPct + dx * 0.8));
      screenStreamState.cursorYPct = Math.max(0, Math.min(1, screenStreamState.cursorYPct + dy * 0.8));
      updateVirtualCursor();
      sendDesktopInput("move");
    } else {
      const pos = getImgRelPos(evt);
      screenStreamState.cursorXPct = pos.xPct;
      screenStreamState.cursorYPct = pos.yPct;
      sendDesktopInput("move");
    }
  });

  const endPointer = (evt) => {
    if (!screenStreamState.isPointerDown) return;
    screenStreamState.isPointerDown = false;
    if (screenStreamState.pressTimer) {
      clearTimeout(screenStreamState.pressTimer);
      screenStreamState.pressTimer = null;
      sendDesktopInput("click");
    }
  };

  els.screenFrame.addEventListener("pointerup", endPointer);
  els.screenFrame.addEventListener("pointercancel", endPointer);

  els.screenFrame.addEventListener("wheel", (evt) => {
    evt.preventDefault();
    const delta = evt.deltaY > 0 ? -120 : 120;
    sendDesktopInput("scroll", { delta_y: delta });
  }, { passive: false });
}

function handleDccCommand(dccCmd) {
  if (dccCmd === "orbit") sendDesktopInput("hotkey", { key: "LMB", modifiers: ["ALT"] });
  if (dccCmd === "focus") sendDesktopInput("key_press", { key: "F" });
  if (dccCmd === "translate") sendDesktopInput("key_press", { key: "W" });
  if (dccCmd === "rotate") sendDesktopInput("key_press", { key: "E" });
  if (dccCmd === "scale") sendDesktopInput("key_press", { key: "R" });
  if (dccCmd === "play") sendDesktopInput("key_press", { key: "SPACE" });
  if (dccCmd === "undo") sendDesktopInput("hotkey", { key: "Z", modifiers: ["CTRL"] });
  if (dccCmd === "redo") sendDesktopInput("hotkey", { key: "Y", modifiers: ["CTRL"] });
  if (dccCmd === "key") sendDesktopInput("key_press", { key: "S" });
}

function openVirtualKeyboardModal() {
  const m = document.getElementById("virtualKeyboardModal");
  if (m) m.hidden = false;
}

function closeVirtualKeyboardModal() {
  const m = document.getElementById("virtualKeyboardModal");
  if (m) m.hidden = true;
}

async function sendVirtualType() {
  const input = document.getElementById("virtualTextInput");
  const text = (input?.value || "").trim();
  if (!text) return;
  await sendDesktopInput("type_text", { text });
  if (input) input.value = "";
}

function toggleFullscreenScreen() {
  if (els.screenShareDrawer) {
    els.screenShareDrawer.classList.toggle("fullscreen");
  }
}

async function refreshJobs() {
  const data = await api("/api/jobs");
  const finishedStates = new Set(["completed", "cancelled", "failed", "rollback_available"]);
  const jobs = Array.isArray(data.jobs) ? data.jobs : [...(data.active_jobs || []), ...(data.finished_jobs || [])];
  state.activeJobs = data.active_jobs || jobs.filter((job) => !finishedStates.has(String(job.status || "")));
  state.finishedJobs = data.finished_jobs || jobs.filter((job) => finishedStates.has(String(job.status || "")));
  
  els.activeJobsList.innerHTML = state.activeJobs.map((j, index) => renderJobCard("active", j, index)).join("") || `<div class="muted">${translateStatus("no_jobs")}</div>`;
  els.finishedJobsList.innerHTML = state.finishedJobs.map((j, index) => renderJobCard("finished", j, index)).join("") || `<div class="muted">${translateStatus("no_finished")}</div>`;
}

function renderJobCard(source, job, index) {
  return `<div class="row">
    <b>${escapeHtml(job.title || friendlyCommand(job.command))}</b> <span class="pill">${escapeHtml(translateStatus(job.status))}</span>
    <div class="muted small">${escapeHtml(job.job_id)}</div>
    <div>${escapeHtml(job.current_step || "")}</div>
    <div class="toolbar top-space">
      <button data-view-job="${source}:${index}">View Logs & Terminal</button>
    </div>
  </div>`;
}

async function refreshJobDetail(jobId) {
  const job = await api(`/api/job?job_id=${encodeURIComponent(jobId)}`);
  els.jobDetail.textContent = JSON.stringify(job, null, 2);
}

async function refreshPipelines() {
  const filter = (els.pipelineFilter.value || "").toLowerCase();
  const data = await api("/api/pipelines");
  state.pipelines = (data.pipelines || []).filter((p) => !filter || p.name.toLowerCase().includes(filter) || p.goal.toLowerCase().includes(filter));
  
  els.pipelinesList.innerHTML = state.pipelines.map((p, index) => `
    <div class="row">
      <b>${escapeHtml(p.name)}</b> <span class="pill">${escapeHtml(p.host || "General")}</span>
      <div>${escapeHtml(p.goal || "")}</div>
      <div class="toolbar top-space">
        <button data-open-pipeline-graph="${index}">Edit in Graph</button>
        <button data-run-pipeline="${index}">Run Remotely</button>
      </div>
    </div>
  `).join("") || '<div class="muted">No pipelines found</div>';
}

async function refreshEvents() {
  const data = await api("/api/events");
  state.events = data.events || [];
  els.eventsList.innerHTML = state.events.map((e) => `
    <div class="row">
      <b>${escapeHtml(e.event_type)}</b> <span class="pill">${escapeHtml(e.severity || "info")}</span>
      <div>${escapeHtml(e.message)} <button class="share-btn-badge" data-share-content="${escapeHtml(e.message)}" data-share-title="Event: ${escapeHtml(e.event_type)}">💬 Share to Channel</button></div>
      <div class="muted small">${e.created_at ? new Date(e.created_at).toLocaleTimeString() : (e.timestamp ? new Date(e.timestamp * 1000).toLocaleTimeString() : "")}</div>
    </div>
  `).join("") || `<div class="muted">${translateStatus("no_events")}</div>`;
}

async function submitPrompt() {
  const promptText = els.prompt.value.trim();
  if (!promptText) return;
  els.prompt.value = "";
  await command("continue_conversation", { prompt: promptText, language: currentLang });
  await refreshEvents();
}

function onClick(event) {
  const target = event.target.closest("button");
  if (!target) return;
  const action = target.dataset.action;
  const commandName = target.dataset.command;
  
  if (action === "change-stream-fps") setStreamFps(target.value);
  if (action === "toggle-trackpad-mode") toggleTrackpadMode();
  if (action === "open-virtual-keyboard") openVirtualKeyboardModal();
  if (action === "close-virtual-keyboard") closeVirtualKeyboardModal();
  if (action === "send-virtual-type") sendVirtualType();
  if (action === "toggle-fullscreen-screen") toggleFullscreenScreen();
  if (target.dataset.dccCmd) handleDccCommand(target.dataset.dccCmd);
  if (action === "send-key") sendDesktopInput("key_press", { key: target.dataset.key });
  if (action === "send-hotkey") sendDesktopInput("hotkey", { key: target.dataset.key, modifiers: [target.dataset.mod] });
  if (action === "change-app-target") {
    graphState.activeAppTarget = target.value;
    refreshScreen(target.value);
  }

  if (action === "change-lang") applyTranslations(target.value);
  if (action === "companion-nav") {
    const view = target.dataset.view || "home";
    showCompanionView(view);
    if (view === "library" && !state.projectLibrary.loaded) loadProjectLibrary();
  }
  if (action === "load-project-library") loadProjectLibrary();
  if (action === "search-project-library") {
    const query = document.getElementById("librarySearchInput")?.value || "";
    loadProjectLibrary({ query, folder: query ? "" : state.projectLibrary.folder });
  }
  if (action === "filter-project-library") {
    state.projectLibrary.kind = target.dataset.kind || "all";
    document.querySelectorAll("#libraryFilters button").forEach((button) => button.classList.toggle("active", button === target));
    loadProjectLibrary();
  }
  if (action === "open-library-folder") loadProjectLibrary({ folder: target.dataset.folder || "", query: "" });
  if (action === "toggle-library-file") toggleLibraryFile(target.dataset.fileId || "");
  if (action === "open-library-file") openProjectLibraryFile(target.dataset.fileId || "", target.dataset.fileName || "");
  if (action === "refresh-library-index") requestProjectIndex(false);
  if (action === "rebuild-library-index") requestProjectIndex(true);
  if (action === "clear-library-selection") {
    state.projectLibrary.selectedFileIds.clear();
    state.projectLibrary.preflight = null;
    const preflight = document.getElementById("batchPreflight");
    if (preflight) preflight.hidden = true;
    renderProjectLibrary();
    loadProjectLibraryPipelines();
  }
  if (action === "preflight-project-batch") preflightProjectBatch();
  if (action === "save-project-batch-plan") saveProjectBatchPlan();
  if (action === "close-batch-preflight") {
    const preflight = document.getElementById("batchPreflight");
    if (preflight) preflight.hidden = true;
  }
  if (action === "filter-companion-jobs") {
    state.companionJobFilter = target.dataset.filter || "all";
    document.querySelectorAll("#companionJobFilter button").forEach((button) => button.classList.toggle("active", button === target));
    renderCompanion();
  }
  if (action === "send-companion-prompt") sendCompanionPrompt();
  if (action === "run-companion-pipeline") {
    const pipeline = state.pipelines[Number(target.dataset.pipelineIndex)];
    if (pipeline) requestRemoteExecutionWith2FA({ pipeline_id: pipeline.id, name: pipeline.name, language: currentLang });
  }
  if (action === "cancel-companion-job") {
    const jobId = target.dataset.jobId;
    if (jobId && window.confirm("Cancel this job on your workstation?")) command("cancel_job", { job_id: jobId }).then(refreshAll);
  }
  if (action === "approve-project-batch") runProjectBatchAction("approve_project_batch", target.dataset.jobId || "");
  if (action === "pause-project-batch") runProjectBatchAction("pause_job", target.dataset.jobId || "");
  if (action === "resume-project-batch") runProjectBatchAction("resume_job", target.dataset.jobId || "");
  if (action === "retry-project-batch") runProjectBatchAction("retry_failed_project_batch", target.dataset.jobId || "");
  if (action === "skip-project-batch-file") runProjectBatchAction(
    "skip_project_batch_file",
    target.dataset.jobId || "",
    { file_id: target.dataset.fileId || "" },
  );
  if (action === "mark-inbox-read") {
    localStorage.aiStudioInboxReadAt = String(Date.now());
    const badge = document.getElementById("inboxNavBadge");
    if (badge) badge.hidden = true;
  }
  if (action === "toggle-advanced-tools" || action === "return-companion") {
    document.body.classList.toggle("advanced-mobile-tools", action === "toggle-advanced-tools");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  if (action === "companion-open-remote") {
    document.body.classList.add("advanced-mobile-tools");
    setStreamFps(state.relayBase ? 1 : 5);
    setTimeout(() => {
      els.screenShareDrawer?.scrollIntoView({ behavior: "smooth", block: "start" });
      refreshScreen(graphState.activeAppTarget);
    }, 80);
  }
  if (action === "switch-pair-tab") switchPairTab(target.dataset.tab);
  if (action === "auto-detect-lan") autoDetectLAN();
  if (action === "select-nearby") {
    state.serverBase = target.dataset.serverBase || "";
    if (state.serverBase) localStorage.aiStudioRemoteServerBase = state.serverBase;
    switchPairTab("qr");
    setPairProgress("verifying", "Workstation found. Scan its desktop code to verify this device.");
  }
  if (action === "confirm-share-smart-channel") confirmShareSmartChannel();
  if (action === "connect-messaging-prompt") { const m = document.getElementById("smartChannelPickerModal"); if (m) m.hidden = true; const msgPanel = document.querySelector('[data-menu="messaging"]'); if (msgPanel) msgPanel.scrollIntoView({ behavior: "smooth" }); }
  if (action === "close-smart-channel-modal") { const m = document.getElementById("smartChannelPickerModal"); if (m) m.hidden = true; }
  if (action === "oauth-login-slack") loginWithOAuth("slack");
  if (action === "oauth-login-discord") loginWithOAuth("discord");
  if (action === "oauth-login-atlassian") loginWithOAuth("atlassian");
  if (action === "oauth-login-clickup") loginWithOAuth("clickup");
  if (action === "send-slack-msg" || action === "test-slack-messaging") sendSlackMessage();
  if (action === "send-discord-msg" || action === "test-discord-messaging") sendDiscordMessage();
  if (action === "save-messaging-settings") saveMessagingSettings();
  if (action === "send-remote-2fa") sendRemote2FA();
  if (action === "verify-2fa") verify2FAPIN();
  if (action === "request-2fa-pin") request2FAPIN();
  if (action === "unpair-device") unpairDevice();
  if (action === "zoom-in") zoomBy(1.15);
  if (action === "zoom-out") zoomBy(0.85);
  if (action === "zoom-reset") zoomReset();
  if (action === "refresh") { loadMessagingSettings(); refreshAll(); }
  if (action === "send-prompt") submitPrompt();
  if (action === "start-pairing") startPairing();
  if (action === "save-pair-url") savePairing(els.pairUrlInput.value);
  if (action === "install-app") installApp();
  if (action === "confirm-remote-run-2fa") confirmRemoteRun2FA();
  if (action === "close-remote-run-2fa") closeRemoteRun2FAModal();
  if (action === "run-graph") runGraphRemotely();
  if (action === "save-graph") saveGraphToWorkstation();
  if (action === "open-node-palette") openNodePalette();
  if (action === "close-node-palette") els.nodePaletteModal.hidden = true;
  if (action === "auto-layout-graph") autoLayoutGraph();
  if (action === "toggle-split-view") toggleSplitView();
  if (action === "clear-graph") {
    graphState.nodes = [];
    graphState.data_links = [];
    graphState.flow_links = [];
    graphState.selectedNodeId = "";
    renderNodeGraph();
  }
  if (action === "delete-selected-node") {
    if (graphState.selectedNodeId) {
      const id = graphState.selectedNodeId;
      graphState.nodes = graphState.nodes.filter((n) => n.id !== id);
      graphState.data_links = graphState.data_links.filter((l) => l.from_node !== id && l.to_node !== id);
      graphState.flow_links = graphState.flow_links.filter((l) => l.from_node !== id && l.to_node !== id);
      graphState.selectedNodeId = graphState.nodes[0]?.id || "";
      renderNodeGraph();
    }
  }
  if (target.dataset.addCatalogItem !== undefined) {
    const item = (graphState.catalog || [])[Number(target.dataset.addCatalogItem)];
    if (item) addCatalogItemToGraph(item);
  }
  if (target.dataset.openPipelineGraph !== undefined) {
    const pipeline = state.pipelines[Number(target.dataset.openPipelineGraph)];
    if (pipeline) loadPipelineGraph(pipeline.id);
  }
  if (target.dataset.runPipeline) {
    const pipeline = state.pipelines[Number(target.dataset.runPipeline)];
    if (pipeline) command("execute_workflow", { pipeline_id: pipeline.id, language: currentLang });
  }
  if (target.dataset.viewJob) {
    const [source, rawIndex] = target.dataset.viewJob.split(":");
    const list = source === "finished" ? state.finishedJobs : state.activeJobs;
    const job = list[Number(rawIndex)];
    if (job) refreshJobDetail(job.job_id);
  }
}

document.addEventListener("click", onClick);
document.addEventListener("change", (event) => {
  if (event.target.classList.contains("lang-select")) {
    applyTranslations(event.target.value);
  }
  if (event.target.id === "streamFpsSelect") {
    setStreamFps(event.target.value);
  }
  if (event.target.id === "appTargetSelect") {
    graphState.activeAppTarget = event.target.value;
    refreshScreen(event.target.value);
  }
  if (event.target.id === "libraryRootSelect") {
    state.projectLibrary.rootId = event.target.value || "";
    state.projectLibrary.folder = "";
    state.projectLibrary.query = "";
    state.projectLibrary.selectedFileIds.clear();
    loadProjectLibrary();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.id === "librarySearchInput") {
    event.preventDefault();
    loadProjectLibrary({ query: event.target.value || "", folder: "" });
  }
});

document.addEventListener("pointerdown", (event) => {
  const pinEl = event.target.closest(".port-pin");
  if (pinEl) {
    const nodeId = pinEl.dataset.nodeId;
    const pinType = pinEl.dataset.pinType;
    const portName = pinEl.dataset.portName;
    const center = getPinCenter(pinEl);
    graphState.connectingPin = {
      node_id: nodeId,
      port_name: portName,
      pin_type: pinType,
      is_output: pinType === "out" || pinType === "flow-out",
      is_flow: pinType.includes("flow"),
      x: center.x,
      y: center.y,
    };
    graphState.tempWireEnd = { x: center.x, y: center.y };
    return;
  }

  const cardHeader = event.target.closest("[data-drag-handle]");
  if (cardHeader) {
    const nodeId = cardHeader.dataset.dragHandle;
    const node = graphState.nodes.find((n) => n.id === nodeId);
    if (node) {
      graphState.selectedNodeId = nodeId;
      graphState.draggingNodeId = nodeId;
      graphState.dragStartX = event.clientX;
      graphState.dragStartY = event.clientY;
      graphState.nodeStartX = node.x;
      graphState.nodeStartY = node.y;
      renderNodeGraph();
    }
    return;
  }

  const cardEl = event.target.closest("[data-node-card]");
  if (cardEl) {
    graphState.selectedNodeId = cardEl.dataset.nodeCard;
    renderNodeGraph();
  }
});

document.addEventListener("pointermove", (event) => {
  if (graphState.draggingNodeId) {
    const dx = (event.clientX - graphState.dragStartX) / state.scale;
    const dy = (event.clientY - graphState.dragStartY) / state.scale;
    const node = graphState.nodes.find((n) => n.id === graphState.draggingNodeId);
    if (node) {
      node.x = Math.max(0, graphState.nodeStartX + dx);
      node.y = Math.max(0, graphState.nodeStartY + dy);
      const cardEl = document.getElementById(node.id);
      if (cardEl) {
        cardEl.style.left = `${node.x}px`;
        cardEl.style.top = `${node.y}px`;
      }
      renderGraphWires();
    }
  }

  if (graphState.connectingPin && els.graphCanvasContainer) {
    const containerRect = els.graphCanvasContainer.getBoundingClientRect();
    graphState.tempWireEnd = {
      x: (event.clientX - containerRect.left) / state.scale,
      y: (event.clientY - containerRect.top) / state.scale,
    };
    renderGraphWires();
  }
});

document.addEventListener("pointerup", (event) => {
  if (graphState.connectingPin) {
    const targetPin = event.target.closest(".port-pin");
    if (targetPin) {
      const from = graphState.connectingPin;
      const toNodeId = targetPin.dataset.nodeId;
      const toPinType = targetPin.dataset.pinType;
      const toPortName = targetPin.dataset.portName;

      if (from.is_flow && toPinType.includes("flow") && from.node_id !== toNodeId) {
        graphState.flow_links.push({ from_node: from.node_id, to_node: toNodeId });
      } else if (!from.is_flow && from.is_output && toPinType === "in" && from.node_id !== toNodeId) {
        graphState.data_links.push({
          from_node: from.node_id,
          from_port: from.port_name,
          to_node: toNodeId,
          to_port: toPortName,
        });
      }
    }
    graphState.connectingPin = null;
    graphState.tempWireEnd = null;
    renderGraphWires();
  }
  graphState.draggingNodeId = null;
});

// Initialization
if (localStorage.aiStudioUserEmail && document.getElementById("remoteEmailInput")) document.getElementById("remoteEmailInput").value = localStorage.aiStudioUserEmail;
if (localStorage.aiStudioUserPhone && document.getElementById("remotePhoneInput")) document.getElementById("remotePhoneInput").value = localStorage.aiStudioUserPhone;
if (state.token && state.serverBase) localStorage.aiStudioRemoteToken = state.token;
if (state.serverBase) localStorage.aiStudioRemoteServerBase = state.serverBase;
initSplashVideo();
applyZoom();
const companionPreview = params.get("preview") === "companion";
if (companionPreview) {
  state.connected = true;
  state.workstationName = "DESKTOP-STUDIO";
  state.status = { active_project: "The Kingdom", pipeline_count: 12, desktop: { active_tab: "Maya" } };
  state.activeJobs = [{ job_id: "preview-job", command: "character_animation_export", status: "executing", current_step: "Validating animation curves", progress: 64, updated_at: new Date().toISOString() }];
  state.finishedJobs = [{ job_id: "preview-done", command: "texture_publish", status: "completed", current_step: "Published", progress: 100, updated_at: new Date(Date.now() - 420000).toISOString() }];
  state.pipelines = [{ id: "preview-pipeline", name: "Maya → Unreal Character", host: "Maya", goal: "Validate and publish the active character" }];
  state.events = [{ event_id: "preview-event", event_type: "job_completed", message: "Texture publish completed successfully.", severity: "info", created_at: new Date(Date.now() - 420000).toISOString() }];
  state.projectLibrary = {
    roots: [{ root_id: "preview-root", name: "The Kingdom" }], rootId: "preview-root", folder: "Characters/Hero", query: "", kind: "all",
    folders: [{ name: "Animations", folder: "Characters/Hero/Animations" }],
    files: [
      { file_id: "preview-ma", name: "hero_rig_v042.ma", relative_path: "Characters/Hero/hero_rig_v042.ma", file_type: "Maya scene", application: "maya", openable: true, size: 18432000, modified_at: new Date().toISOString() },
      { file_id: "preview-png", name: "hero_basecolor.png", relative_path: "Characters/Hero/hero_basecolor.png", file_type: "PNG image", application: "image", openable: true, size: 6291456, modified_at: new Date(Date.now() - 86400000).toISOString() },
    ],
    selectedFileIds: new Set(),
    pipelines: [{ id: "preview-library-pipeline", name: "Character Publish", host: "maya", goal: "Validate and publish", compatible: true, blocker_count: 0 }],
    preflight: null, loaded: true, status: { file_count: 218, version: 4, scan_running: false },
  };
}
setPaired(Boolean(companionPreview || (state.token && state.serverBase) || (state.relayToken && state.relaySession && state.relayBase)));
if (companionPreview) { renderCompanion(); renderProjectLibrary(); renderProjectLibraryPipelines(); }
applyTranslations();
const connectionModeLabel = document.getElementById("connectionModeLabel");
if (connectionModeLabel) connectionModeLabel.textContent = state.relayBase ? "Secure remote relay" : "Secure local connection";
if (["qr", "autodetect", "manual"].includes(params.get("tab"))) switchPairTab(params.get("tab"));
renderNodeGraph();
setupInteractiveScreenControls();
// Keep the costly desktop image stream off until Remote view is explicitly opened.
setStreamFps(0);
if (state.relayPairingCode) {
  exchangeRelayPairingCode(state.relayPairingCode).catch((error) => showPairError(error?.message));
} else if (state.pairingCode) {
  state.serverBase = location.origin;
  exchangePairingCode(state.pairingCode, state.serverBase).catch((error) => showPairError(error?.message));
} else if ((state.token && state.serverBase) || (state.relayToken && state.relaySession && state.relayBase)) {
  loadMessagingSettings(); refreshAll();
}
setInterval(() => {
  if ((state.token && state.serverBase) || (state.relayToken && state.relaySession && state.relayBase)) refreshAll();
}, 6000);


document.addEventListener("change", (event) => {
  if (event.target.id === "smartChannelFilter") renderSmartChannelsList();
  if (event.target.id === "require2FAForRemoteRunToggle") {
    localStorage.aiStudioRequire2FAForRemoteRun = event.target.checked ? "true" : "false";
    state.require2FAForRemoteRun = event.target.checked;
  }
});


document.addEventListener("input", (event) => {
  if (event.target.classList.contains("exec-otp")) {
    const idx = Number(event.target.dataset.execOtp);
    const val = event.target.value;
    if (val && idx < 5) {
      const next = document.querySelector(`[data-exec-otp="${idx + 1}"]`);
      if (next) next.focus();
    }
  }
});


document.addEventListener("click", (event) => {
  const pill = event.target.closest("[data-smart-channel-idx]");
  if (pill) {
    const idx = Number(pill.dataset.smartChannelIdx);
    const list = fetchedSmartChannels.length ? fetchedSmartChannels : defaultSmartChannels;
    pendingSharePayload.targetChannel = list[idx];
    renderSmartChannelsList();
  }
  const shareBtn = event.target.closest("[data-share-content]");
  if (shareBtn) {
    const content = shareBtn.dataset.shareContent;
    const title = shareBtn.dataset.shareTitle || "Shared Snippet";
    openSmartChannelPicker(content, title);
  }
});


/* ==========================================================================
   STANDALONE OFFLINE MOBILE TOUCH IMAGE EDITOR ENGINE
   ========================================================================== */
class StandaloneMobileImageEditor {
  constructor() {
    this.canvas = document.getElementById("mobileStandaloneCanvas");
    if (!this.canvas) return;
    this.ctx = this.canvas.getContext("2d");
    this.tool = "brush";
    this.size = 18;
    this.opacity = 1.0;
    this.color = "#16f26a";
    this.tilt = 0;
    this.mask = "none";
    this.isDrawing = false;
    this.lastX = 0;
    this.lastY = 0;
    
    // Multi-Layer System
    this.layers = [];
    this.activeLayerIndex = 0;
    
    this.initLayers();
    this.bindEvents();
    this.renderLayerList();
    this.composite();
  }

  initLayers() {
    const bgLayer = this.createLayer("Background");
    const bgCtx = bgLayer.canvas.getContext("2d");
    bgCtx.fillStyle = "#141c26";
    bgCtx.fillRect(0, 0, this.canvas.width, this.canvas.height);

    const mainLayer = this.createLayer("Layer 1");
    this.layers = [bgLayer, mainLayer];
    this.activeLayerIndex = 1;
  }

  createLayer(name) {
    const c = document.createElement("canvas");
    c.width = this.canvas.width;
    c.height = this.canvas.height;
    return { name, canvas: c, visible: true, opacity: 1.0 };
  }

  activeLayer() {
    return this.layers[this.activeLayerIndex] || this.layers[0];
  }

  activeCtx() {
    return this.activeLayer().canvas.getContext("2d");
  }

  bindEvents() {
    const el = this.canvas;
    const getPos = (e) => {
      const rect = el.getBoundingClientRect();
      const clientX = (e.touches && e.touches.length > 0) ? e.touches[0].clientX : e.clientX;
      const clientY = (e.touches && e.touches.length > 0) ? e.touches[0].clientY : e.clientY;
      return {
        x: (clientX - rect.left) * (el.width / rect.width),
        y: (clientY - rect.top) * (el.height / rect.height)
      };
    };

    const start = (e) => {
      e.preventDefault();
      this.isDrawing = true;
      const pos = getPos(e);
      this.lastX = pos.x;
      this.lastY = pos.y;

      if (this.tool === "fill") {
        const ctx = this.activeCtx();
        ctx.fillStyle = this.color;
        ctx.fillRect(0, 0, el.width, el.height);
        this.isDrawing = false;
        this.composite();
      } else if (this.tool === "picker") {
        const c = this.ctx.getImageData(pos.x, pos.y, 1, 1).data;
        const hex = "#" + ((1 << 24) + (c[0] << 16) + (c[1] << 8) + c[2]).toString(16).slice(1);
        this.color = hex;
        document.getElementById("mBrushColor").value = hex;
        this.isDrawing = false;
      }
    };

    const move = (e) => {
      if (!this.isDrawing) return;
      e.preventDefault();
      const pos = getPos(e);
      const ctx = this.activeCtx();

      ctx.save();
      ctx.globalAlpha = this.opacity;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";

      if (this.tool === "eraser") {
        ctx.globalCompositeOperation = "destination-out";
        ctx.lineWidth = this.size;
        ctx.beginPath();
        ctx.moveTo(this.lastX, this.lastY);
        ctx.lineTo(pos.x, pos.y);
        ctx.stroke();
      } else {
        ctx.globalCompositeOperation = "source-over";
        ctx.strokeStyle = this.color;
        ctx.lineWidth = this.size;
        ctx.beginPath();
        ctx.moveTo(this.lastX, this.lastY);
        ctx.lineTo(pos.x, pos.y);
        ctx.stroke();
      }

      ctx.restore();
      this.lastX = pos.x;
      this.lastY = pos.y;
      this.composite();
    };

    const stop = () => {
      this.isDrawing = false;
    };

    el.addEventListener("mousedown", start);
    el.addEventListener("mousemove", move);
    el.addEventListener("mouseup", stop);
    el.addEventListener("touchstart", start, { passive: false });
    el.addEventListener("touchmove", move, { passive: false });
    el.addEventListener("touchend", stop);

    // Inputs listener
    document.getElementById("mBrushSize")?.addEventListener("input", (e) => this.size = Number(e.target.value));
    document.getElementById("mBrushOpacity")?.addEventListener("input", (e) => this.opacity = Number(e.target.value) / 100);
    document.getElementById("mBrushColor")?.addEventListener("change", (e) => this.color = e.target.value);
    document.getElementById("mBrushTilt")?.addEventListener("input", (e) => this.tilt = Number(e.target.value) / 100);
    document.getElementById("mBrushMask")?.addEventListener("change", (e) => this.mask = e.target.value);
  }

  composite() {
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    for (const l of this.layers) {
      if (l.visible) {
        this.ctx.globalAlpha = l.opacity;
        this.ctx.drawImage(l.canvas, 0, 0);
      }
    }
    this.ctx.globalAlpha = 1.0;
  }

  addLayer() {
    const l = this.createLayer(`Layer ${this.layers.length}`);
    this.layers.push(l);
    this.activeLayerIndex = this.layers.length - 1;
    this.renderLayerList();
    this.composite();
  }

  deleteLayer() {
    if (this.layers.length <= 1) return;
    this.layers.splice(this.activeLayerIndex, 1);
    this.activeLayerIndex = Math.max(0, this.layers.length - 1);
    this.renderLayerList();
    this.composite();
  }

  clearActiveLayer() {
    const ctx = this.activeCtx();
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (this.activeLayerIndex === 0) {
      ctx.fillStyle = "#141c26";
      ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);
    }
    this.composite();
  }

  renderLayerList() {
    const listEl = document.getElementById("mLayerList");
    if (!listEl) return;
    document.getElementById("mLayerCount").textContent = `${this.layers.length} Layers`;
    listEl.innerHTML = this.layers.map((l, i) => `
      <div class="m-layer-item ${i === this.activeLayerIndex ? "active" : ""}" onclick="window.mEditor.selectLayer(${i})">
        <button onclick="event.stopPropagation(); window.mEditor.toggleLayerVis(${i})" style="min-height:26px; padding:2px 6px">${l.visible ? "👁" : "🚫"}</button>
        <span style="flex:1">${l.name}</span>
        <input type="range" min="0" max="100" value="${Math.round(l.opacity*100)}" style="width:60px" onclick="event.stopPropagation()" oninput="window.mEditor.setLayerOp(${i}, this.value)">
      </div>
    `).join("");
  }

  selectLayer(index) {
    this.activeLayerIndex = index;
    this.renderLayerList();
  }

  toggleLayerVis(index) {
    if (this.layers[index]) {
      this.layers[index].visible = !this.layers[index].visible;
      this.renderLayerList();
      this.composite();
    }
  }

  setLayerOp(index, val) {
    if (this.layers[index]) {
      this.layers[index].opacity = Number(val) / 100;
      this.composite();
    }
  }

  saveLocal() {
    const dataUrl = this.canvas.toDataURL("image/png");
    localStorage.aiStudioSavedMobileCanvas = dataUrl;
    alert("💾 Sketch saved locally in Mobile Storage (Works 100% Offline)!");
  }

  exportPng() {
    const dataUrl = this.canvas.toDataURL("image/png");
    const a = document.createElement("a");
    a.href = dataUrl;
    a.download = `Mobile_Sketch_${Date.now()}.png`;
    a.click();
  }

  async sendToPc() {
    const dataUrl = this.canvas.toDataURL("image/png");
    try {
      const res = await api("/api/command", { method: "POST", body: JSON.stringify({ command: "send_mobile_image_to_desktop", payload: { image_data: dataUrl } }) });
      if (res && res.ok) alert("📲 Drawing sent & opened in Desktop Tech Connector Image Editor!");
      else alert("Notice: " + (res.error || "PC Disconnected (Saved locally)"));
    } catch (e) {
      alert("⚡ Standalone Mode: Sketch saved locally. Will sync when PC connects.");
      this.saveLocal();
    }
  }

  async pushToDcc() {
    const dataUrl = this.canvas.toDataURL("image/png");
    try {
      const res = await api("/api/command", { method: "POST", body: JSON.stringify({ command: "push_texture_to_dcc", payload: { image_data: dataUrl, target: "active_dcc" } }) });
      if (res && res.ok) alert("⚡ Texture pushed to active DCC viewport!");
      else alert("Notice: " + (res.error || "DCC Disconnected (Saved locally)"));
    } catch (e) {
      alert("⚡ Standalone Mode: Texture edit saved locally.");
      this.saveLocal();
    }
  }

  applyFilter(filterType) {
    const ctx = this.activeCtx();
    const w = this.canvas.width, h = this.canvas.height;
    const imgData = ctx.getImageData(0, 0, w, h);
    const data = imgData.data;

    if (filterType === "cel") {
      const step = 255 / 3;
      for (let i = 0; i < data.length; i += 4) {
        data[i] = Math.round(data[i] / step) * step;
        data[i+1] = Math.round(data[i+1] / step) * step;
        data[i+2] = Math.round(data[i+2] / step) * step;
      }
    } else if (filterType === "sketch") {
      for (let i = 0; i < data.length; i += 4) {
        const gray = 0.299 * data[i] + 0.587 * data[i+1] + 0.114 * data[i+2];
        if (gray < 80) {
          data[i] = 30; data[i+1] = 40; data[i+2] = 70;
        } else {
          data[i] = 245; data[i+1] = 245; data[i+2] = 240;
        }
      }
    } else if (filterType === "sepia") {
      for (let i = 0; i < data.length; i += 4) {
        const r = data[i], g = data[i+1], b = data[i+2];
        data[i] = Math.min(255, 0.393 * r + 0.769 * g + 0.189 * b);
        data[i+1] = Math.min(255, 0.349 * r + 0.686 * g + 0.168 * b);
        data[i+2] = Math.min(255, 0.272 * r + 0.534 * g + 0.131 * b);
      }
    } else if (filterType === "pixel") {
      const blockSize = 8;
      for (let y = 0; y < h; y += blockSize) {
        for (let x = 0; x < w; x += blockSize) {
          const idx = (y * w + x) * 4;
          const r = Math.round(data[idx] / 32) * 32;
          const g = Math.round(data[idx+1] / 32) * 32;
          const b = Math.round(data[idx+2] / 32) * 32;
          for (let by = 0; by < blockSize && (y + by) < h; by++) {
            for (let bx = 0; bx < blockSize && (x + bx) < w; bx++) {
              const bIdx = ((y + by) * w + (x + bx)) * 4;
              data[bIdx] = r; data[bIdx+1] = g; data[bIdx+2] = b;
            }
          }
        }
      }
    }

    ctx.putImageData(imgData, 0, 0);
    this.composite();
  }
}

// Global initialization
document.addEventListener("DOMContentLoaded", () => {
  window.mEditor = new StandaloneMobileImageEditor();
});

document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-action]");
  if (!t) return;
  const act = t.dataset.action;
  if (act === "m-set-tool") {
    const tool = t.dataset.tool;
    if (window.mEditor) {
      window.mEditor.tool = tool;
      ["brush","airbrush","pencil","eraser","fill","picker"].forEach(id => {
        const b = document.getElementById("mTool" + id.charAt(0).toUpperCase() + id.slice(1));
        if (b) b.classList.toggle("active", id === tool);
      });
    }
  } else if (act === "m-apply-filter") {
    const filter = t.dataset.filter;
    if (window.mEditor) window.mEditor.applyFilter(filter);
  } else if (act === "m-set-atmos") {
    const lvl = Number(t.dataset.level);
    const op = Math.max(20, Math.min(100, 100 - (3 - lvl) * 20));
    document.getElementById("mBrushOpacity").value = op;
    if (window.mEditor) window.mEditor.opacity = op / 100;
  } else if (act === "m-add-layer") {
    if (window.mEditor) window.mEditor.addLayer();
  } else if (act === "m-delete-layer") {
    if (window.mEditor) window.mEditor.deleteLayer();
  } else if (act === "m-clear-canvas") {
    if (window.mEditor) window.mEditor.clearActiveLayer();
  } else if (act === "mobile-save-local") {
    if (window.mEditor) window.mEditor.saveLocal();
  } else if (act === "mobile-export-png") {
    if (window.mEditor) window.mEditor.exportPng();
  } else if (act === "mobile-send-pc") {
    if (window.mEditor) window.mEditor.sendToPc();
  } else if (act === "mobile-push-dcc") {
    if (window.mEditor) window.mEditor.pushToDcc();
  }
});

