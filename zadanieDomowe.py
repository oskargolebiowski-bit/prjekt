kolejka=[]
aktualny_numer = 0
while True:
    print()
    print("1. Dodaj osobę")
    print("2. wycofaj osoby")
    print("3. Pokaż osoby")
    print("4. obsłuż klienta")
    print("5. koniec")
    wybierz = input("Wybierz opcję: ")
    if wybierz == "1":
        imie = input("Podaj swoje imię: ")
        aktualny_numer += 1
        kolejka.append((aktualny_numer, imie))
        print(f"{imie} został dodany do kolejki. Twój numer w kolejce to {aktualny_numer}.")
    elif wybierz == "2":
        numer = int(input("Podaj numer osoby do wycofania: "))
        for i in range(len(kolejka)):
            if kolejka[i][0] == numer:
                kolejka.pop(i)
            break
    elif wybierz == "3":
        print("Aktualna kolejka:")
        for i in range(len (kolejka)):
            print(f"{i + 1}. nr {kolejka[i][0]} - {kolejka[i][1]}")

    elif wybierz == "4":
        print("Obsługiwany klient:", kolejka[0][1])
        kolejka.pop(0)
    elif wybierz == "5":
        print("Koniec programu.")
        break