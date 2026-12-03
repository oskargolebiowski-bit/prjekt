
def dodaj(a, b):
    return a + b

def odejmij(a, b):
    return a - b

def pomnoz(a, b):
    return a * b

def podziel(a, b):
    if b == 0:
        return "Błąd!"
    return a / b
def pobierz_liczby():
    tekst = input("Podaj dwie liczby rozdzielone spacją: ")

    czesci = tekst.split()
    return float(czesci[0]), float(czesci[1])

liczba1, liczba2 = pobierz_liczby()

print("\nWybierz operację:")
print("1 - Dodawanie (+)")
print("2 - Odejmowanie (-)")
print("3 - Mnożenie (*)")
print("4 - Dzielenie (/)")

wybor = input("Wpisz numer operacji (1/2/3/4): ")

if wybor == '1':
    wynik = dodaj(liczba1, liczba2)
    print(f"\nWynik: {liczba1} + {liczba2} = {wynik}")
elif wybor == '2':
    wynik = odejmij(liczba1, liczba2)
    print(f"\nWynik: {liczba1} - {liczba2} = {wynik}")
elif wybor == '3':
    wynik = pomnoz(liczba1, liczba2)
    print(f"\nWynik: {liczba1} * {liczba2} = {wynik}")
elif wybor == '4':
    wynik = podziel(liczba1, liczba2)
    print(f"\nWynik: {liczba1} / {liczba2} = {wynik}")
else:
    print("\nNiepoprawny wybór operacji!")
