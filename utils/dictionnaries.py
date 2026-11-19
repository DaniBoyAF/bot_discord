import datetime

def rgbtohex(r,g,b):
    return f'#{r:02x}{g:02x}{b:02x}'

def valid_ip_address(adress):
    s = adress.split(".")
    drapeau = len(s)==4
    for element in s:
        if not (element.isdigit() and 0<=int(element)<=255):
            drapeau = False
    return drapeau

black = "#000000"
white = "#FFFFFF"
green = "#00FF00"
blue = "#0000FF"
yellow = "#FFD700"
red = "#FF0000"
purple = "#880088"
gold = "#FFD700"
grey = "#4B4B4B"


tyres_dictionnary = {
    0:"Macio",
    16: "Macio",
    17: "Médio",
    18: "Duro",
    7: "Intermediário",
    8: "Molhado",
    #F2 2024
    11: "Supermacio",
    12: "Macio",
    13: "Médio",
    14: "Duro",
    15: "Chuva"
    
}

tyres_color_dictionnary = {
    0:"#FF0000",
    16: "#FF0000",
    17: "#FFD700",
    18: "#FFFFFF",
    7: "#00FF00",
    8: "#0000FF"
}

track_dictionary = { #(track name, highNumber=Small on canvas, x_offset, y_offset)
    0: ("melbourne", 3.5, 300, 300),
    1: ("paul_ricard", 2.5, 500, 300),
    2: ("shanghai", 2, 300, 300),
    3: ("sakhir", 2, 600, 350),
    4: ("catalunya", 2.5, 400, 300),
    5: ("monaco", 2, 300, 300),
    6: ("montreal", 3, 300, 100),
    7: ("silverstone", 3.5, 400, 250),
    8: ("hockenheim", 2, 300, 300),
    9: ("hungaroring", 2.5, 400, 300),
    10: ("spa", 3.5, 500, 350),
    11: ("monza", 4, 400, 300),
    12: ("singapore", 2, 400, 300),
    13: ("suzuka", 2.5, 500, 300),
    14: ("abu_dhabi", 2, 500, 250),
    15: ("texas", 2, 400, 50),
    16: ("brazil", 2, 600, 250),
    17: ("austria", 2, 300, 300),
    18: ("sochi", 2, 300, 300),
    19: ("mexico", 2.5, 500, 500),
    20: ("baku", 3, 400,400),
    21: ("sakhir_short", 2, 300, 300),
    22: ("silverstone_short", 2, 300, 300),
    23: ("texas_short", 2, 300, 300),
    24: ("suzuka_short", 2, 300, 300),
    25: ("hanoi", 2, 300, 300),
    26: ("zandvoort", 2, 500, 300),
    27: ("imola", 2, 500, 300),
    28: ("portimao", 2, 300, 300),
    29: ("jeddah", 4,500, 350),
    30:("Miami", 2,400,300),
    31:("Las Vegas", 4,400, 300),
    32:("Losail", 2.5,400,300),
    41:("Zandvoort R", 2, 400, 300),
    42:("Madrid", 2, 400, 300),
}


teams_color_dictionary = {
    -1: "#FFFFFF",
    # F1 2024/2025 (IDs antigos)
    0: "#00C7CD",  # Mercedes
    1: "#FF0000",  # Ferrari
    2: "#0000FF",  # Red Bull
    3: "#5097FF",  # Williams
    4: "#00902A",  # Aston Martin
    5: "#009BFF",  # Alpine
    6: "#00446F",  # AlphaTauri / RB
    7: "#95ACBB",  # Haas
    8: "#FFAE00",  # McLaren
    9: "#980404",  # Alfa Romeo / Sauber
    # F1 2025/2026 (novos IDs)
    220: "#27F4D2",  # Mercedes
    221: "#E8002D",  # Ferrari
    222: "#3671C6",  # Red Bull
    223: "#64C4FF",  # Williams
    224: "#229971",  # Aston Martin
    225: "#FF87BC",  # Alpine
    226: "#6692FF",  # RB / Racing Bulls
    227: "#B6BABD",  # Haas
    228: "#FF8000",  # McLaren
    229: "#52E252",  # Kick Sauber / Audi
    230: "#003087",  # Cadillac (novo)
    # F2 2024
    41: "#000000",
    104: "#009FE3",
    44: "#1E5BC6",
    10: "#002F6C",
    11: "#E6007E",
    12: "#122B7A",
    13: "#1A1A1A",
    14: "#DC0000",
    15: "#FFD800",
    16: "#0080FF",
    17: "#7C4DFF",
    18: "#E91E63",
    255: "#670498",
}

teams_name_dictionary = {
    -1: "Unknown",
    # IDs antigos (F1 2024)
    0: "Mercedes",
    1: "Ferrari",
    2: "Red Bull",
    3: "Williams",
    4: "Aston Martin",
    5: "Alpine",
    6: "Alpha Tauri",
    7: "Haas",
    8: "McLaren",
    9: "Alfa Romeo",
    # Novos IDs (F1 25/26)
    220: "Mercedes",
    221: "Ferrari",
    222: "Red Bull",
    223: "Williams",
    224: "Aston Martin",
    225: "Alpine",
    226: "RB",
    227: "Haas",
    228: "McLaren",
    229: "Sauber",
    230: "Cadillac",
    # F2 2024
    41: "Multi",
    104: "MP Motorsport",
    255: "Van Amersfoort",
    44: "Carlin",
    10: "DAMS",
    11: "Virtuosi",
    12: "Campos",
    13: "Charouz",
    14: "PREMA",
    15: "ART Grand Prix",
    16: "Trident",
    17: "Hitech",
    18: "PHM Racing",
}
weather_dictionary = {
    0: "☀️ Clear",
    1: "🌥️ Light Cloud",
    2: "☁️ Overcast",
    3: "🌦️ Light Rain",
    4: "🌧️ Heavy Rain",
    5: "⛈️ Storm"           # Tempête
}

fuel_dict = {
    0: "Lean",
    1: "Standard",
    2: "Rich",
    3: "Max"
}

pit_dictionary = {
    0: "",
    1: "PIT",
    2: "PIT"
}

ERS_dictionary = {
    0: "NONE",
    1: "MEDIUM",
    2: "HOTLAP",
    3: "OVERTAKE",
    -1: "PRIVÉE"
}

session_dictionary = {
    4:  "Short P",
    5: "Q1",
    6: "Q2",
    7: "Q3",
    8: "Short Qualifying",
    9: "One-Shot Qualifying",
    10: "Sprint Shootout 1",
    11: "Sprint Shootout 2",
    12: "Sprint Shootout 3",
    13: "Short Sprint Shootout",
    14: "One-Shot Sprint Shootout",
    15: "Race",
    18: "Time Trial"  # mantive o seu 15
}

color_flag_dict = {
    0: white, 1: green, 2: blue, 3: yellow, 4: red
}

DRS_dict = {0: "", 1: "DRS"}

WeatherForecastAccuracy = {
    -1: "Unknown",
    0: "Parfaite",
    1: "Approximative"
}

packetDictionnary = {
    0:"MotionPacket",
    1:"SessionPacket",
    2:"LapDataPacket",
    3:"EventPacket",
    4:"ParticipantsPacket",
    5:"CarSetupPacket",
    6:"CarTelemetryPacket",
    7:"CarStatusPacket",
    8:"FinalClassificationPacket",
    9:"LobbyInfoPacket",
    10:"CarDamagePacket",
    11:"SessionHistoryPacket",
    12:"TyreSets",
    13:"MotionEx",
    14:"Time Trial"

}

safetyCarStatusDict = {
    0:"",
    1:"SC",
    2:"VSC",
    3:"FL",
    4:""
}



def conversion(millis, mode):  # mode 1 = titre, mode 2 = last lap
    if mode == 1:
        texte = str(datetime.timedelta(seconds=millis))
        liste = texte.split(":")
        return f"{liste[1]} min {liste[2]}s"
    elif mode == 2:
        seconds, millis = millis // 1000, millis%1000
        minutes, seconds = seconds // 60, seconds%60
        if (minutes!=0 or seconds!=0 or millis!=0) and (minutes>=0 and seconds<10):
            seconds = "0"+str(seconds)

        if millis//10 == 0:
            millis="00"+str(millis)
        elif millis//100 == 0:
            millis="0"+str(millis)
        
        if minutes != 0:
            return f"{minutes}:{seconds}.{millis}"
        else:
            return f"{seconds}.{millis}"


def string_code(packet):
    string = ""
    for i in range(4):
        string += packet.m_event_string_code[i]
    return string