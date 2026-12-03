Oskar Gołębiowski • 29 paź
import random

# 1
def pobierz_liczbe(komunikat):
    wartosc = input(komunikat)
    return float(wartosc)
# 2
def mniejsza_liczbunia1(a, b):
    return min(a, b)
# 3
def losowanko():
    dzien = f"{random.randint(1, 28):02d}"
    miesiac = f"{random.randint(1, 12):02d}"
    rok = random.randint(1970, 2023)
   
    return f"{dzien}-{miesiac}-{rok}"