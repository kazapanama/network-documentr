"""Шпаргалка режиму «Схема»: що вводити на якому пристрої й навіщо. Лише дані, без GUI.

SHEETS: [(вкладка, вступ, [(команда або шлях у меню, навіщо)], примітка)]
Рядок із COMMAND = True можна скопіювати й вставити в термінал; решта — кроки у вебінтерфейсі.
"""
from dataclasses import dataclass, field


@dataclass
class Step:
    text: str
    why: str
    command: bool = True


@dataclass
class Sheet:
    title: str
    intro: str
    steps: list = field(default_factory=list)
    note: str = ""

    def commands(self) -> str:
        """Усі команди одним блоком для вставки в термінал. Рядки з <…> треба спершу дописати, тож їх тут немає."""
        return "\n".join(s.text for s in self.steps if s.command and "<" not in s.text) + "\n"


SHEETS = [
    Sheet("Cisco Catalyst", "SSH або консоль, режим enable (запрошення з #). Увесь запис — в один файл на комутатор.", [
        Step("terminal length 0", "Вивід іде суцільно, без --More--. Діє лише до кінця сесії."),
        Step("show cdp neighbors detail", "Головне для схеми: який сусід на якому порту з обох боків, його модель та IP."),
        Step("show lldp neighbors", "Те саме для не-Cisco: Fortinet, точки доступу, NAS. CDP їх не бачить."),
        Step("show lldp neighbors detail", "Додає моделі й IP. Таблиця вище теж потрібна: старі IOS не пишуть тут свій порт."),
        Step("show mac address-table", "Що ввімкнено в кожен порт. З неї ж виводяться зв'язки, коли CDP і LLDP мовчать."),
        Step("show etherchannel summary", "З яких портів складено Po: кілька кабелів стануть одним каналом."),
        Step("show version", "Модель і серійник самого комутатора."),
    ], "Nexus: замість show etherchannel summary є show port-channel summary, але склад Po звідти програма поки не читає. "
       "Описи портів є в show running-config, але там і паролі: додавай, лише якщо файл лишається в тебе."),
    Sheet("Cisco SG / CBS (вебка)", "Комутатори з вебінтерфейсом. SSH у них типово вимкнений: вмикаємо у вебці, далі працюємо в терміналі.", [
        Step("Security → TCP/UDP Services → SSH Service: Enable → Apply",
             "Відкриває командний рядок. Копіювати таблиці з браузера не варто: програма їх майже не розпізнає.", False),
        Step("terminal datadump", "Те саме, що terminal length 0 на Catalyst: вивід без зупинок."),
        Step("show cdp neighbors", "Сусіди Cisco й порти з обох боків."),
        Step("show lldp neighbors", "Сусіди інших виробників."),
        Step("show mac address-table", "Що ввімкнено в кожен порт. ARP не підійде: там IP і VLAN, а фізичного порту немає."),
        Step("Security → TCP/UDP Services → SSH Service: зняти → Apply", "Якщо SSH вмикався лише заради схеми.", False),
    ], "Логін можуть спитати двічі: спершу PuTTY, потім сам комутатор. Це нормально.\n"
       "SG200 не має командного рядка, а на SG250 SSH залежить від версії прошивки. Тоді вистачить "
       "show cdp neighbors detail із сусіднього Catalyst: комутатор буде на схемі з портами, "
       "лише без списку того, що ввімкнено в нього самого."),
    Sheet("FortiSwitch", "SSH на сам FortiSwitch.", [
        Step("get system status", "Модель і серійник."),
        Step("get switch lldp neighbors-summary", "Сусіди й порти з обох боків. CDP тут не потрібен: Catalyst має віддавати LLDP (lldp run)."),
        Step("diagnose switch mac-address list", "Що ввімкнено в кожен порт."),
        Step("diagnose switch trunk list", "З яких портів складено транк (LAG)."),
    ], "Якщо зупиняється на --More--, тисни пробіл: ці сліди програма прибирає сама."),
    Sheet("FortiGate", "Коли FortiSwitch керуються з FortiGate (FortiLink), усе знімається з нього, без входу на кожен.", [
        Step("diagnose switch-controller switch-info mac-table", "Таблиці MAC усіх керованих комутаторів одразу."),
        Step("diagnose switch-controller switch-info lldp neighbors-summary <серійник>", "Сусіди. Окремо для кожного комутатора."),
        Step("diagnose switch-controller switch-info trunk status <серійник>", "Склад транків. Теж для кожного."),
    ], "Серійники видно у виводі першої команди або в меню WiFi & Switch Controller → Managed FortiSwitches. "
       "Сам FortiGate з'явиться на схемі через LLDP сусідніх комутаторів."),
]
