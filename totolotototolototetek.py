import random

a = random.randint(1, 23)
b = random.randint(1, 23)
c = random.randint(1, 23)
wylosowane = [a, b, c]

print("Komputer wylosował 3 liczby od 1 do 23. Teraz Twoja kolej!")

liczby_gracza = []
liczby_gracza.append(int(input("Podaj 1 liczbę: ")))
liczby_gracza.append(int(input("Podaj 2 liczbę: ")))
liczby_gracza.append(int(input("Podaj 3 liczbę: ")))

print(f"\nLiczby komputera: {wylosowane}")
print(f"Twoje liczby: {liczby_gracza}")

# Sprawdzanie trafienia za pomoca petli
trafione = []
for liczba in liczby_gracza:
    if liczba in wylosowane:
        trafione.append(liczba)

# Wyswietlanie wyniku
if len(trafione) > 0:
    print(f"Brawo! Trafiłeś {len(trafione)} z 3 liczb: {trafione}")
else:
    print("Niestety, nie trafiłeś żadnej liczby.")


    #quiz
import random

baza_pytan = [
    {"pytanie": "Czy wieloryb jest ssakiem? (tak/nie): ", "odpowiedz": "tak"},
    {"pytanie": "Czy stolica Polski to Kraków? (tak/nie): ", "odpowiedz": "nie"},
    {"pytanie": "Czy Python to język programowania? (tak/nie): ", "odpowiedz": "tak"},
    {"pytanie": "Czy Słońce krąży wokół Ziemi? (tak/nie): ", "odpowiedz": "nie"},
    {"pytanie": "Czy banan to botanicznie jagoda? (tak/nie): ", "odpowiedz": "tak"}
]

pytania_do_gry = random.sample(baza_pytan, 3)

punkty = 0

print("Witaj w Quizie wiedzy! Odpowiedz na 3 pytania wpisując 'tak' lub 'nie'.\n")

for i, element in enumerate(pytania_do_gry, 1):
    print(f"Pytanie {i}: {element['pytanie']}")
    odpowiedz_gracza = input("Twoja odpowiedź: ").strip().lower()
    
    if odpowiedz_gracza == element["odpowiedz"]:
        print("Poprawna odpowiedź! +1 punkt\n")
        punkty += 1
    else:
        print(f"Zła odpowiedź. Prawidłowa to: {element['odpowiedz']}\n")

print("--- KONIEC GRY ---")
print(f"Twój końcowy wynik to: {punkty} na 3 punkty.")

import random
pytanie = int(input("Zadaj pytanie "))
odp = random.randint(1,7)
if odp == 1:
    print("tak")
elif odp == 2:
    print("nie")
elif odp == 3
    print("zdecydowanie tak")
elif odp == 4
    print("zdecydowanie nie")
elif odp == 5
    print("nie wiem")
elif odp == 6
    print("spróbuj pózniej")
elif odp == 7
    print("absolutnie tak")
