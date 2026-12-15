"""Готовые плейлисты: собираются из каталога сами, админу ничего вести не нужно.

Справочник подборок — данные (подпись, размер); КАК подборка собирается — код по
`CollectionKind` в `MusicCatalogService`: новое правило отбора меняет поведение, а не
подпись, поэтому это энум, а не строка справочника.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.music.search import fold


class CollectionKind(StrEnum):
    CURATED = "curated"
    WEEK_HITS = "week_hits"  # больше всего РАЗНЫХ слушателей за 7 дней
    NEW = "new"              # последние добавленные слушателями
    BEST = "best"            # больше всего сохранений и прослушиваний за всё время


@dataclass(frozen=True, slots=True)
class Collection:
    kind: CollectionKind
    title: str
    subtitle: str
    size: int
    slug: str = ""
    keys: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return self.slug or self.kind.value


def _mix(slug: str, title: str, subtitle: str, songs: tuple[str, ...]) -> Collection:
    keys = tuple(fold(song) for song in songs)
    return Collection(CollectionKind.CURATED, title, subtitle, len(keys), slug, keys)


MIXES = (
    _mix("vip_qazaq", "VIP Қазақ", "Қазіргі қазақ сахнасының хиттері", (
        "Kairat Nurtas & V $ X V PRiNCE — Aq pen Qara",
        "Sadraddin & Bakr — Sagynysh",
        "Ирина Кайратовна — Айдахар",
        "V $ X V PRiNCE — Асылым",
        "Sadraddin — Аэропорт",
        "Yenlik — 16 Qyz",
        "RaiM — Жаным-Ау, Сен",
        "Kalifarniya & Kairat Nurtas — Ademi",
        "Ирина Кайратовна — Балуюсь",
        "Jah Khalib — Медина",
        "Shiza & Aikyn Tolepbergen — Sen!",
        "Ninety One — Қайтадан",
        "Miras Zhugunusov — Зымыран",
        "Sadraddin — Melodrama",
        "V $ X V PRiNCE — Су (feat. De Lacure)",
        "Jazzdauren — Дарите женщинам цветы",
        "Kalifarniya — Puerto-Rico",
        "Yenlik — Meili",
        "V $ X V PRiNCE — Дом 50 (feat. Кисло-Сладкий & Bonah)",
        "RaiM — Дискотека из 90",
    )),
    _mix("hip_hop", "Top Hip-Hop", "АҚШ хип-хопы мен рэп классикасы", (
        "Kendrick Lamar — Money Trees (feat. Jay Rock)",
        "Kanye West — Flashing Lights (feat. Dwele)",
        "Drake — God's Plan",
        "50 Cent — In Da Club",
        "Kanye West — Stronger",
        "Eminem — Lose Yourself",
        "JAŸ-Z — 03' Bonnie & Clyde (feat. Beyoncé Knowles)",
        "Kanye West — Can't Tell Me Nothing",
        "Eminem — Without Me",
        "50 Cent — Ayo Technology (feat. Justin Timberlake & Timbaland)",
        "JAŸ-Z & Kanye West — No Church in the Wild (feat. Frank Ocean & The-Dream)",
        "The Weeknd & Playboi Carti — Timeless",
        "Eminem — Mockingbird",
        "Eminem — Superman (feat. Dina Rae)",
        "Akon — Smack That (feat. Eminem)",
    )),
    _mix("qazaq", "Қазақша", "Қазақ тіліндегі сүйікті әндер", (
        "Kairat Nurtas — Әдемі",
        "Kazybek Kuraiysh — Бақытыңды табасың",
        "Sadraddin — Kimdi kinalaisyn?",
        "Erke Esmahan — Қайда",
        "Adilet Zhaugashar — Маған ұнаған",
        "Kairat Nurtas — Асыл жарым",
        "RaiM — Bul mahabbat",
        "Kazybek Kuraiysh — Таптым-Ау Сені",
        "Aikyn Tolepbergen — Сүйгенім",
        "Sadraddin — Aq koilek",
        "Toregali Toreali — Таңғажайып",
        "Kazybek Kuraiysh — Ана",
        "Qarakesek — Ауылдың қызы",
        "Toregali Toreali — Сен болмасаң (feat. Moldir Auelbekova)",
        "Kairat Nurtas — Сағындым сені",
        "Adilet Zhaugashar — Ойға аласың ба?",
        "Aikyn Tolepbergen — Алтыным",
        "Sadraddin — Ұмытылмас күн",
        "Toregali Toreali — Аққуым",
        "Kazybek Kuraiysh — Suiemin",
    )),
    _mix("global", "Шетелдік хиттер", "Әлемдік поп пен радио хиттері", (
        "The Weeknd — Blinding Lights",
        "Billie Eilish — BIRDS OF A FEATHER",
        "Lady Gaga & Bruno Mars — Die With A Smile",
        "Ed Sheeran — Shape of You",
        "ROSÉ — APT.",
        "Michael Jackson — Billie Jean",
        "The Weeknd — Save Your Tears",
        "Rihanna — Diamonds",
        "HUNTR/X — Golden",
        "The Weeknd — Starboy (feat. Daft Punk)",
        "Imagine Dragons — Thunder",
        "Bruno Mars — Grenade",
        "Lady Gaga — Poker Face",
        "Billie Eilish — WILDFLOWER",
        "Shakira — Waka Waka",
        "Lana Del Rey — Summertime Sadness",
        "Luis Fonsi — Despacito (feat. Daddy Yankee)",
        "Michael Jackson — Chicago",
        "Billie Eilish — lovely",
        "The Weeknd — The Hills",
    )),
    _mix("rap", "Рэп", "Miyagi, MACAN, Баста және т.б.", (
        "Miyagi & Эндшпиль — I Got Love (feat. Рем Дигга)",
        "Skryptonite — Moskva lyubit...",
        "MACAN — red flag",
        "Basta — Кинолента",
        "Miyagi — 15 (feat. Endshpil & MATRANG)",
        "Xcho & MACAN — Memories",
        "Miyagi & Эндшпиль — Untouchable (feat. Рем Дигга)",
        "OG BUDA — Строчки о Бывших",
        "MACAN & SCIRENA — IVL",
        "Miyagi — Туча",
        "Jah Khalib — На своём вайбе (feat. Гуф)",
        "Miyagi — Zatoichi (feat. PAPILLON)",
        "MACAN — TSM",
        "Miyagi — Дорога (feat. Mav-d & TumaniYO)",
        "Miyagi & Эндшпиль — Люби меня (feat. Sимптом)",
        "Skryptonite — не расслабляйся",
        "Miyagi & Эндшпиль — Fire Man",
        "Basta — Сансара (feat. Диана Арбенина, Александр Ф. Скляр, Сергей Бобунец, "
        "SUNSAY, Скриптонит & АНТ)",
        "Miyagi — Бездна (feat. Endshpil & Mav-d)",
        "Miyagi & Andy Panda — Minor",
    )),
    _mix("kz_rap", "Qazaq Rap", "Қазақстанның хип-хоп сахнасы", (
        "Ирина Кайратовна — 5000",
        "Shiza — TER",
        "V $ X V PRiNCE — MONEY",
        "Skryptonite — Moskva lyubit...",
        "Qarakesek — REAL",
        "Ирина Кайратовна — Айдахар",
        "Shiza & PUZA — 667",
        "V $ X V PRiNCE — Дом 50 (feat. Кисло-Сладкий & Bonah)",
        "Skryptonite — не расслабляйся",
        "Yenlik — 16 Qyz",
        "Ирина Кайратовна — 30 не аут",
        "Jah Khalib — Воу-воу палехчэ",
        "Shiza — Kõk tu",
        "V $ X V PRiNCE & De Lacure — Big City Life",
        "Skryptonite — Baby mama",
        "QARAKESEK — У шу",
        "Ирина Кайратовна — Балуюсь",
        "Shiza — ALA (Basqa)",
        "V $ X V PRiNCE — Суета",
        "Yenlik — Meili",
    )),
    _mix("toi", "Той хиттері", "Би мен мерекеге арналған әндер", (
        "Kairat Nurtas — Қазақша ламбада",
        "Kalifarniya — Oi barekeldi",
        "RaiM — Дискотека из 90",
        "Aikyn Tolepbergen — Пах Пах",
        "Aikyn Tolepbergen — Ерке Қыз",
        "Kairat Nurtas — Туған Күн",
        "Kairat Nurtas — Ақ келін",
        "Kairat Nurtas — Эх, Қарындас",
        "Toregali Toreali — Ханшайым",
        "Adilet Zhaugashar — Миллионым - Миллиардым",
        "Erke Esmahan — Қайда",
        "Adilet Zhaugashar — Маған ұнаған",
        "RaiM — Oh My Love",
        "Toregali Toreali — Алло",
        "Toregali Toreali — До Ре Ми",
        "RaiM — Oiyndy aitshy (feat. Erke)",
    )),
    _mix("night", "Түнгі қала", "Түнгі жолға арналған музыка", (
        "The Neighbourhood — Sweater Weather",
        "Arctic Monkeys — Do I Wanna Know?",
        "The Neighbourhood — Reflections",
        "The Weeknd — The Hills",
        "Arctic Monkeys — 505",
        "The Neighbourhood — Daddy Issues",
        "The Weeknd, JENNIE & Lily Rose Depp — One Of The Girls",
        "The Neighbourhood — Softcore",
        "Arctic Monkeys — I Wanna Be Yours",
        "Lana Del Rey — Summertime Sadness",
        "Arctic Monkeys — Why'd You Only Call Me When You're High?",
        "The Neighbourhood — Nervous",
        "The Neighbourhood — A Little Death",
        "The Neighbourhood — Afraid",
        "The Neighbourhood — Cry Baby",
    )),
    _mix("love", "Махаббат", "Екі жүрекке арналған әндер", (
        "RaiM — Жаным-Ау, Сен",
        "Kazybek Kuraiysh — Suiemin",
        "Kairat Nurtas — Сені сүйем",
        "Sadraddin — Mahabbatym",
        "Kazybek Kuraiysh — Korkemim",
        "Kairat Nurtas — Екеуміз",
        "Sadraddin — Qolymnan usta",
        "Мейір Қайрат — Баянды махаббат",
        "Kairat Nurtas — Сен менің адамымсың (From Брат Или Брак 3)",
        "Kairat Nurtas — Нәзік Гүлім",
        "Kazybek Kuraiysh — Алыстама менен",
        "Kazybek Kuraiysh — Сағындым сені",
        "Kairat Nurtas — Аңсайды жаным",
        "RaiM — Bul mahabbat",
        "Miras Zhugunusov — Ойлай берем",
        "Kairat Nurtas — Шыдаймын",
    )),
    _mix("dance", "Dance Party", "Би алаңына арналған хиттер", (
        "Don Omar — Danza Kuduro",
        "Flo Rida — Low (feat. T-Pain)",
        "Shakira — Hips Don't Lie (feat. Wyclef Jean)",
        "PSY — GANGNAM STYLE (강남스타일)",
        "INNA — Hot",
        "Pitbull — I Know You Want Me (Calle Ocho)",
        "The Black Eyed Peas — My Humps",
        "INNA — Amazing",
        "Enrique Iglesias — Bailando (Spanish Version) (feat. Gente De Zona & Descemer Bueno)",
        "Crazy Frog — Axel F",
        "INNA — Caliente",
        "PSY — Gentleman",
        "Lady Gaga — Poker Face",
        "HammAli & Navai — Пустите меня на танцпол",
        "Akon — Right Now (Na Na Na)",
        "Luis Fonsi — Despacito (feat. Daddy Yankee)",
    )),
    _mix("k_pop", "K-Pop", "Корея поп-сахнасы мен саундтректер", (
        "BLACKPINK — How You Like That",
        "ROSÉ — APT.",
        "BABYMONSTER — DRIP",
        "BLACKPINK — Pink Venom",
        "HUNTR/X — Golden",
        "CODE KUNST & Jung Kook — Love is Blind",
        "BLACKPINK — Kill This Love",
        "PSY — GANGNAM STYLE (강남스타일)",
        "BLACKPINK — Shut Down",
        "PSY — Gentleman",
    )),
    _mix("nostalgia", "Сағыныш", "2000–2010 жылдардағы хиттер", (
        "Akon — Right Now (Na Na Na)",
        "The Black Eyed Peas — My Humps",
        "50 Cent — Ayo Technology (feat. Justin Timberlake & Timbaland)",
        "Crazy Frog — Axel F",
        "Lady Gaga — Poker Face",
        "Flo Rida — Low (feat. T-Pain)",
        "Ed Sheeran — Shape of You",
        "INNA — Amazing",
        "Shakira — Waka Waka",
        "Akon — Smack That (feat. Eminem)",
        "Vremya i Steklo — Name 505",
        "Luis Fonsi — Despacito (feat. Daddy Yankee)",
        "Rihanna — Diamonds",
        "Bruno Mars — Grenade",
        "Lana Del Rey — Summertime Sadness",
        "PSY — GANGNAM STYLE (강남스타일)",
    )),
)


COLLECTIONS: tuple[Collection, ...] = (
    *MIXES,
    Collection(CollectionKind.WEEK_HITS, "Аптаның хиттері", "Осы аптада ең көп тыңдалғандар", 30),
    Collection(CollectionKind.NEW, "Жаңа әндер", "Тыңдаушылар соңғы қосқандар", 30),
    Collection(CollectionKind.BEST, "Үздіктер", "Ең көп сақталған әндер", 50),
)


def get_collection(key: str) -> Collection | None:
    return next((c for c in COLLECTIONS if c.key == key), None)
