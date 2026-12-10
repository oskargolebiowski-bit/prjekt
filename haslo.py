def sila_hasla(haslo):
    dlugosc = len(haslo)
    if dlugosc >= 12:
        return "silne"
    elif dlugosc >= 8:
        return "srednie"
    else:
        return "slabe"


print(sila_hasla("Infotech2026"))
