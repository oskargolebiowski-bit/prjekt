import random

# 1. Losowanie 3 unikalnych liczb od 1 do 23
wylosowane = set(random.sample(range(1, 24), 3))

# 2. Pobieranie 3 liczb od gracza
gracz = set()
print("Podaj 3 różne liczby od 1 do 23:")

while len(gracz) < 3:
    try:
        liczba = int(input(f"Podaj liczbę {len(gracz) + 1}: "))
        if liczba < 1 or liczba > 23:
            print("Liczba musi być z zakresu od 1 do 23!")
        elif liczba in gracz:
            print("Już podałeś tę liczbę!")
        else:
            gracz.add(liczba)
    except ValueError:
        print("To nie jest prawidłowa liczba!")

trafione = wylosowane.intersection(gracz)

print(" WYNIKI ")
print(f"Wylosowane liczby: {sorted(list(wylosowane))}")
print(f"Twoje liczby:      {sorted(list(gracz))}")
print(f"Liczba trafień:    {len(trafione)}")

if trafione:
    print(f"Trafione liczby:   {sorted(list(trafione))}")
else:
    print("Niestety, nic nie trafiłeś.")
