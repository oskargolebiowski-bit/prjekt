import random

tajna_liczba = random.randint(1, 100)
liczba_prob = 0
print("Witaj w grze 'Zgadnij liczbę'!")
while True:
    liczbunia = input("Podaj liczbę od 1 do 100: ")
    liczba_prob += 1

    if int(liczbunia) < tajna_liczba:
        print("Twoja liczba jest za mała!")
    elif int(liczbunia) > tajna_liczba:
        print("Twoja liczba jest za duża!")
    else:
        print("Brawo! Odgadłeś liczbę!")
        print(liczba_prob)
        break
