# network-documentr

Робить Word-документацію комутатора чи фаєрвола з його конфігурації. Даєш програмі `show running-config` (Cisco Catalyst або Small Business — SG/SF/CBS) чи `show full-configuration` (FortiGate, FortiSwitch) — отримуєш DOCX з таблицями портів, VLAN та IP-адрес. Вендор визначається сам.

Режим **Схема мережі** з виводів `show mac address-table`, `show cdp neighbors`, `show lldp neighbors` (Cisco і FortiSwitch) малює схему для Visio: хто до кого й яким портом під'єднаний, і що ввімкнено в кожен комутатор.

Кнопка **Аудит** показує, що на пристрої недолаштовано: telnet і відкритий SNMP, порти без режиму в VLAN 1, транки з усіма VLAN, адмінка на WAN тощо — з готовими командами для виправлення, а для пристроїв із вебінтерфейсом ще й зі шляхом у меню. Які категорії перевіряти на конкретному пристрої, вибирається галочками.

![Перша сторінка документа для Cisco Catalyst](docs/document.png)

## Запуск

Завантаж `network-documentr.exe` з [Releases](https://github.com/kazapanama/network-documentr/releases/latest) — один файл, Python не потрібен.

<img src="docs/app.png" width="480" alt="Вікно програми з двома завантаженими конфігураціями">

1. **Завантажити конфігурації** — вибери один чи кілька файлів або перетягни їх на кнопку.
2. Перевір **модель** і **серійний номер**. Вони підтягуються самі, якщо у файлі є вивід `show inventory` / `show version` (Cisco) чи `get system status` (Fortinet); інакше впиши вручну або лиши порожніми.
3. **Створити DOCX**. Для одного файлу програма спитає, куди зберегти, для кількох — папку, і збереже кожен як `<hostname>_doc.docx`.
4. **Аудит** — окреме вікно з тим, що недолаштовано (див. нижче). Короткий підсумок видно одразу в рядку під назвою файлу.

Спробувати без свого обладнання: у [`examples/`](examples) лежать демо-конфіги Cisco і FortiGate; `cisco-messy-switch.txt` — Catalyst, на якому аудиту є що сказати, `cisco-sg350.txt` — те саме для комутатора з вебінтерфейсом.

## Аудит: що недолаштовано

<img src="docs/audit.png" width="640" alt="Вікно аудиту: категорії з галочками ліворуч, знахідки з командами та шляхом у вебінтерфейсі праворуч">

Кожна знахідка — рівень (**КРИТИЧНО** / **ВАЖЛИВО** / **ПОРАДА**), що саме не так, чим це загрожує, де (порти стиснуті в діапазони: `Gi1/0/1-6, Gi1/0/9`) і як виправити — готові команди, для портів одразу `interface range`. Кілька конфігів — кілька вкладок. Звіт можна скопіювати або зберегти в DOCX (таблиця в стилі основного документа) чи TXT; «Зберегти всі…» пише `<hostname>_audit.docx` для кожного.

**Категорії.** Ліворуч — список категорій із кількістю знахідок: Паролі й облікові записи, Доступ до керування, SNMP, Час і журнали, Службове, Spanning-tree, Port-security, DHCP snooping, Невикористані порти, DTP, VLAN і транки, Описи портів, Політики фаєрвола. Зняв галочку — категорія зникає зі звіту, з підсумку й зі збережених файлів (у них лишається рядок, які категорії вимкнено). Вибір запам'ятовується окремо для кожного пристрою (за hostname) у `%APPDATA%\network-documentr\audit.json`: на одному комутаторі port-security обов'язковий, на іншому не потрібен — аудит у них різний. Port-security типово вимкнено там, де його немає на жодному порту; де він уже використовується, порти без нього потрапляють у звіт.

**Де це у вебінтерфейсі.** Для пристроїв, якими керують через браузер, під командами є шлях у меню — наприклад `Security → TCP/UDP Services → зняти Telnet Service`:

| Пристрій | Вебінтерфейс |
|---|---|
| Cisco SG/SF 200, 300, 500 (прошивка 1.x) | старий інтерфейс Small Business |
| Cisco 250, 350, 550, CBS (прошивка 2.x, 3.x) | новий інтерфейс; там, де шлях відрізняється від старого, показано потрібний варіант — серію видно з рядка версії в заголовку конфігу |
| FortiGate | FortiOS 7.x; для параметрів, яких у GUI немає, так і написано — «лише CLI» |
| FortiSwitch (standalone) | порти, VLAN, STP, доступ до керування |

Catalyst (IOS / IOS-XE) — лише команди.

**Cisco IOS / IOS-XE**

| Що перевіряється | Приклади знахідок |
|---|---|
| Паролі | `enable password` замість `enable secret`, `username … password`, немає `service password-encryption` |
| Віддалений доступ | telnet або незадане `transport input` на VTY, немає `access-class`, `exec-timeout 0 0`, `login local` без користувачів, спільний пароль на лінії, немає `ip ssh version 2`, увімкнено `ip http server` |
| SNMP | community `public`/`private`, RW, без ACL |
| Службове | немає NTP, syslog, часових міток і часового поясу в логах, банера; стандартний hostname; `ip domain lookup`; L2-комутатор без `ip default-gateway`; класичний PVST; немає DHCP snooping; BPDU Guard без `errdisable recovery` |
| Порти | порожні й не вимкнені порти, порти без `switchport mode` (DTP), access у VLAN 1, без BPDU Guard / PortFast (з урахуванням глобальних `… default`), транки з усіма VLAN, native VLAN 1, не вимкнений DTP, access-порти без port-security, port-security без самого `switchport port-security`, порти без опису, L3-порти без адреси не вимкнені |
| VLAN | порти посилаються на неоголошені VLAN (оголошення списком `vlan 10-19,100` враховується), оголошені VLAN без жодного порту (крім службових 1002–1005), керування у VLAN 1 |

**Cisco Small Business (SG/SF 200–550, CBS)**

| Що перевіряється | Приклади знахідок |
|---|---|
| Доступ до керування | увімкнений `ip telnet server`, вебінтерфейс по HTTP, вимкнений SSH, немає `management access-class`, `exec-timeout 0` |
| Паролі | стандартний користувач `cisco`, `no passwords complexity enable` |
| SNMP | community `public`/`private`, rw/su, без адреси станції моніторингу |
| Службове | немає `sntp server`, `logging host`, часового поясу, банера, шлюзу за замовчуванням; стандартний hostname |
| Spanning-tree | `no spanning-tree`, класичний STP, `spanning-tree disable` на порту, access-порти без BPDU Guard, BPDU Guard без `errdisable recovery` |
| Порти й VLAN | порти у VLAN 1, транки з усіма VLAN (прошивка 2.x+), native VLAN 1, port-security без увімкнення, access-порти без port-security, порти без опису, неоголошені й невикористані VLAN, керування у VLAN 1 |

Ця платформа пише в конфіг лише змінені налаштування: порт, якого не чіпали, у `show running-config` відсутній, тож аудит бачить тільки порти, що там є (про це нагадує рядок угорі звіту). Типовий режим порту береться з версії прошивки: 1.x — trunk, 2.x і новіші — access. Глобальні перевірки запускаються, лише коли файл починається із заголовка `config-file-header`.

**FortiGate / FortiSwitch**

| Що перевіряється | Приклади знахідок |
|---|---|
| Доступ до керування | `allowaccess` з http/telnet, https/ssh/snmp на WAN-інтерфейсі |
| Адміністратори | без trusted hosts, логін `admin`, без 2FA, `admintimeout` понад 15 хв, вимкнена політика паролів |
| Криптографія | `strong-crypto disable`, TLS 1.0/1.1 для адмінки |
| Службове | вимкнений NTP або custom без серверів, логи нікуди не відправляються, SNMP `public` або без обмеження hosts, стандартний hostname |
| Політики | accept «all → all ALL», accept без логування |
| FortiSwitch | `allowed-vlans-all`, вимкнений STP, native VLAN 1, порти без опису |

Аудит обережний: якщо у файлі немає потрібної секції (фрагмент конфігу замість `show full-configuration`, немає `line vty`), відповідні перевірки пропускаються, а не провалюються, — і про це написано вгорі звіту. Порожні `line vty` без `login`/AAA нікого не пускають і не перевіряються.

## Схема мережі для Visio

![Схема, відкрита у Visio: ядро, доступ, FortiSwitch, фаєрвол і точки доступу з підписаними портами](docs/topology.png)

1. Зніми виводи з комутаторів і збережи у файли: по файлу на пристрій або весь запис терміналу одним. Можна й скопіювати з PuTTY та натиснути **Вставити** (Ctrl+V).
2. Перемкнись на **Схема мережі** і накидай файли. Їх можна додавати частинами; hostname береться з запрошення (`SW-1#show …`), а якщо його немає — впиши назву в рядку файлу.
3. **Намалювати схему** — перегляд усіх сторінок (коліщатко — масштаб, тягни мишкою, подвійний клік — уся сторінка), далі **Зберегти для Visio…**.

| | Cisco | FortiSwitch |
|---|---|---|
| Сусіди (найточніше) | `show cdp neighbors`, `show lldp neighbors`, обидва й з `detail` | `get switch lldp neighbors-summary`, `… neighbors-detail` |
| Таблиця MAC | `show mac address-table` (Catalyst, 4500/6500, Nexus, SG/CBS) | `diagnose switch mac-address list` |
| Склад LAG | `show etherchannel summary` | `diagnose switch trunk list` |
| Описи портів | `show running-config` | `show full-configuration` |

Керовані FortiSwitch можна зняти всі разом із FortiGate: `diagnose switch-controller switch-info mac-table`, `… lldp neighbors-summary <серійник>`, `… trunk status <серійник>`.

Кнопка **Що вводити?** у програмі показує ці команди для Catalyst, SG/CBS, FortiSwitch і FortiGate з поясненням, навіщо кожна. На SG/CBS спершу треба ввімкнути SSH у вебінтерфейсі: `Security → TCP/UDP Services → SSH Service`.

Обов'язкового набору немає: схема будується з того, що є. З `detail` на ній з'являються моделі й IP.

**У файлі Visio** перша сторінка — уся мережа, далі по сторінці на комутатор: порт → MAC, виробник, VLAN. Лінії — звичайні з'єднувачі, приклеєні до портів: посунеш пристрій — лінія піде за ним.

**Як знаходяться зв'язки.** Суцільна лінія — пристрої самі назвали один одного через CDP або LLDP. Помаранчевий пунктир — зв'язок виведено з таблиць MAC: якщо комутатор A бачить клієнтів B на порту 48, а B бачить клієнтів A на порту 24, то ці порти дивляться один на одного. Для цього потрібні таблиці з обох боків, і краще зняті в робочий час: записи живуть 5 хвилин, і порожня нічна таблиця нічого не доведе. Сіра крапкова лінія — здогад, який варто перевірити.

**Невідомий комутатор** — порт, на якому від 4 MAC (число змінюється), а CDP і LLDP мовчать, або місце, де сходяться кілька твоїх комутаторів, а виводів з нього немає.

Спробувати: [`examples/topology/`](examples/topology) — вигадана мережа з шести комутаторів.

## Що потрапляє в документ

- **Шапка** — hostname, модель, серійний номер, MGMT IP, дата.
- **Фізичні порти** — опис, режим (access / trunk / routed), access чи native VLAN, дозволені VLAN на транку. У примітці: Voice VLAN, PortFast, RootGuard, BPDUGuard, Port Security, членство в Port-channel, shutdown (такі порти виділено кольором).
- **Port-channel та VLAN-інтерфейси** — режим та IP-адреса.
- **VLAN definitions** — якщо в конфігурації є `vlan N` з `name`.

Fortinet: FortiGate (`config system interface` — physical, vlan, aggregate, loopback, tunnel) і standalone FortiSwitch (`config switch physical-port|interface|trunk|vlan`).

Cisco Small Business (SG/SF/CBS): імена портів зводяться до звичних (`gigabitethernet1` → `Gi1`, `interface vlan 10` → `Vlan10`), VLAN беруться з `vlan database`, назви — з `interface vlan N` / `name`, port-security — з `port security …`. У документі будуть лише порти, які є в конфігу (незмінені порти ця платформа не показує).

**MGMT IP** береться так:
- Cisco — з `ip ssh source-interface`, інакше перший `ip address`;
- Fortinet — інтерфейс `mgmt` / `mgmt1` / `management`, інакше інтерфейс з `allowaccess` ssh/https, інакше перший IP.

Файл читається як UTF-8, CP1251 або Latin-1 — що підійде.

## Модель і серійний номер

Виконай додаткові команди в тій самій сесії терміналу й збережи весь вивід в один файл разом із конфігурацією.

**Cisco**

```
show running-config
show inventory          ← модель (PID) і серійний номер (SN)
show version            ← запасний варіант
```

Порядок пошуку: перший рядок `PID: … , SN: …` з `show inventory` (шасі або головний юніт стека; формат Small Business без ком теж читається) → `Model number` / `System serial number` з `show version` → `Processor board ID` (старі платформи, напр. 3750).

**Fortinet**

```
show full-configuration
get system status       ← серійний номер (рядок Serial-Number:)
```

Модель береться із заголовка конфігурації (`#config-version=FGT60E-7.2.5-…` → `FGT60E`), окрема команда не потрібна.

## З вихідного коду

Python 3.10+.

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Тести (594 — парсери Cisco, Small Business і Fortinet, DOCX-білдер, аудит і схема):

```bat
pip install pytest
python -m pytest tests/
```

Довідник виробників за MAC (`assets/oui.txt.gz`) — реєстр IEEE з пакунка [netaddr](https://pypi.org/project/netaddr/); оновлюється через `tools/build_oui.py`.

Збірка exe — `build.bat` (бере Python з `.venv`), результат у `dist\network-documentr.exe`. Прапорець `--collect-all=docx` обов'язковий: без нього exe не знайде шаблон `docx/templates/default.docx` і впаде при запуску.

## Інтерфейси Cisco

| Тип                  | Скорочення | Таблиця              |
|----------------------|------------|----------------------|
| GigabitEthernet      | Gi         | Фізичні порти        |
| FastEthernet         | Fa         | Фізичні порти        |
| TenGigabitEthernet   | Te         | Фізичні порти        |
| TwentyFiveGigE       | Twe        | Фізичні порти        |
| FortyGigabitEthernet | Fo         | Фізичні порти        |
| HundredGigE          | Hu         | Фізичні порти        |
| Management           | Mgmt       | Фізичні порти        |
| Port-channel         | Po         | Port-channel та VLAN |
| Vlan                 | Vlan       | Port-channel та VLAN |
| Loopback             | Lo         | Port-channel та VLAN |
