# PyInstaller spec для MaxVision (one-folder бандл).
#
# Сборка:  pyinstaller --noconfirm build_tools\web_MVS.spec   (или просто build.bat)
# Результат: dist\web_MVS\  — самодостаточная папка с MaxVision.exe и его копией web_MVS.exe: обновлялки версий до
# переименования принимают только архив с web_MVS.exe и запускают именно его (имя папки и архива поэтому тоже прежние).
#
# Особенности:
# * ассеты (page\, Driver\, VERSION) PyInstaller кладёт в подпапку _internal\;
#   код находит их через sys._MEIPASS (см. paths.py: BUNDLE_DIR).
# * collect_all('genicam'/'harvesters') — у них нативные .pyd/DLL, без явного
#   сбора PyInstaller их пропустит и камера не заведётся.
# * pymodbus (страница /microscope) копируется в _internal\pymodbus как datas
#   напрямую (import pymodbus + путь к папке пакета). Пакет чистый python (нативных
#   .pyd нет), поэтому копия папкой проще collect_all и вдобавок fail-fast: если
#   pymodbus не установлен в сборочном venv — сборка падает с ModuleNotFoundError
#   прямо тут, а не выпускает молча-битый бандл (как раньше падал старт микроскопа).
#   ВАЖНО: pymodbus должен стоять в venv, которым собирает PyInstaller (см. requirements).
# * uvicorn выбирает loop/protocol-реализации динамически по строке "app:app",
#   поэтому тянем все его подмодули + локальные модули как hiddenimports.
# * рядом с MaxVision.exe собирается ОТДЕЛЬНЫЙ SelfCheck.exe (selfcheck.py) — проверка всех модулей
#   ТЕМ ЖЕ бандлом (общие _internal\): оба exe в одном COLLECT, зависимости не дублируются (MERGE).
# * asyncua (OPC UA, только чтение — opcua_client.py) импортируется лениво внутри функций: PyInstaller его сам не
#   увидит, поэтому collect_all('asyncua') (+ cryptography тянется его хуком). scripts\opcua_sim.py кладём в бандл —
#   SelfCheck.exe на нём проверяет, что OPC UA с шифрованием реально работает из собранного exe.
# * PySide6/shiboken6 исключены — в коде не используются (лишние ~150-200 МБ).

import os

from PyInstaller.utils.hooks import collect_all, collect_submodules

root = os.path.dirname(SPECPATH)

datas = [(os.path.join(root, 'page'), 'page'), (os.path.join(root, 'Driver'), 'Driver'), (os.path.join(root, 'VERSION'), '.')]
binaries = []
hiddenimports = ['app', 'camera_core', 'rtsp_store', 'net_tools', 'paths', 'logger', 'updater', 'diag', 'net_diag',
                 # сканер камер; scan_grab запускается отдельным процессом того же exe (MaxVision.exe --scan-grab)
                 'scan_service', 'scan_grab',
                 'dahua_control', 'sdk_gige', 'camera_params', 'board_guard', 'console_guard',
                 'crash_guard', 'crash_report', 'sqlite_guard',
                 # микроскоп (страница /microscope): плата по Modbus TCP + автомат
                 'microscope_service', 'microscope_plc', 'microscope_fsm', 'plate_config', 'sv_source',
                 # источник данных аппарата по OPC UA (вкладка «ПЛК»)
                 'opcua_client', 'plc_source', 'stage_map']
# selfcheck.py грузит модули по имени строкой (importlib) — PyInstaller их не увидит сам
selfcheck_imports = ['selfcheck', 'data_maintenance', 'cv_analyzer', 'cv_fracture', 'cv_client', 'video_client', 'services', 'cv_store', 'fracture_lab', 'approach_advice', 'boil_archive',
                     'autostart', 'multipart', 'starlette', 'fastapi', 'pydantic']
hiddenimports += collect_submodules('uvicorn')
# вложенная обёртка MVS SDK (mvsdk/) — динамические импорты, тянем все подмодули
hiddenimports += collect_submodules('mvsdk')
# camera_core — пакет (бывший camera_core.py): подмодули тоже явно, чтобы ничего не потерялось
hiddenimports += collect_submodules('camera_core')

for pkg in ('genicam', 'harvesters', 'asyncua'):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# pymodbus — копируем всю папку пакета в _internal\pymodbus (см. шапку файла)
import pymodbus as _pymodbus
datas += [(os.path.dirname(_pymodbus.__file__), 'pymodbus')]
datas += [(os.path.join(root, 'scripts/opcua_sim.py'), 'scripts')]       # эмулятор OPC UA для SelfCheck.exe
datas += [(os.path.join(root, 'scripts/migrate_to_sqlite.py'), 'scripts')]   # перенос журналов в SQLite — его проверяет SelfCheck.exe

a = Analysis(
    [os.path.join(root, 'run.py')],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        'PySide6', 'PySide6_Addons', 'PySide6_Essentials', 'shiboken6',
        'PyQt5', 'PyQt6', 'tkinter', 'matplotlib',
    ],
    noarchive=False,
)

sc = Analysis(
    [os.path.join(root, 'selfcheck.py')],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + selfcheck_imports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        'PySide6', 'PySide6_Addons', 'PySide6_Essentials', 'shiboken6',
        'PyQt5', 'PyQt6', 'tkinter', 'matplotlib',
    ],
    noarchive=False,
)

maintenance = Analysis([os.path.join(root, 'data_maintenance.py')], pathex=[], binaries=[], datas=[], hiddenimports=[])

# Общие зависимости поставляются один раз в _internal.
MERGE((a, 'run', 'MaxVision'), (sc, 'selfcheck', 'SelfCheck'),
      (maintenance, 'data_maintenance', 'DataMaintenance'))

pyz = PYZ(a.pure)
pyz_sc = PYZ(sc.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MaxVision',
    icon=os.path.join(root, 'maxvision.ico'),
    console=True,
    strip=False,
    upx=False,
    # встраиваем манифест requireAdministrator: exe всегда запускается от админа
    # (нужно для сетевых функций: jumbo, фильтр GigE). UAC-запрос при старте — один раз,
    # без ручной настройки «Запуск от имени администратора».
    uac_admin=True,
)

# SelfCheck.exe — без UAC: проверка только читает и работает в песочнице
exe_sc = EXE(
    pyz_sc,
    sc.scripts,
    [],
    exclude_binaries=True,
    name='SelfCheck',
    console=True,
    strip=False,
    upx=False,
)

exe_maintenance = EXE(
    PYZ(maintenance.pure), maintenance.scripts, [], exclude_binaries=True,
    name='DataMaintenance', console=True, strip=False, upx=False, uac_admin=True,
)

coll = COLLECT(
    exe_maintenance,
    maintenance.binaries,
    maintenance.datas,
    exe,
    a.binaries,
    a.datas,
    exe_sc,
    sc.binaries,
    sc.datas,
    strip=False,
    upx=False,
    name='web_MVS',
)

# копия под прежним именем — для обновления с версий до переименования, старых ярлыков и задач автозапуска
import shutil
shutil.copy2(os.path.join(DISTPATH, 'web_MVS', 'MaxVision.exe'), os.path.join(DISTPATH, 'web_MVS', 'web_MVS.exe'))
