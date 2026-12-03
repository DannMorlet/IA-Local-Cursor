import sys, time
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.matematicas import resolver, parece_matematica

casos = sys.argv[1:] or [
    "Cuanto es 53 x 233?",
    "cuanot es 233 x 212 x 5252 x2324 x.232 x.23455 ?",
    "2+2", "7 - 10", "1/3 + 1/6", "22/7 entre 3", "5 por 8 mas 3",
    "2^100", "100!", "1/0", "0/0", "raiz cuadrada de 144", "raiz cubica de -27",
    "raiz quinta de 32", "√2", "raiz de -4", "15% de 340", "12 al cuadrado", "el cubo de 5",
    "log base 2 de 8", "logaritmo de 1000", "ln(e^3)", "sen(30°)", "cos(pi/3)",
    "deriva x^3 sen(x)", "segunda derivada de e^(2x)", "derivada de x^x", "d/dx ln(x^2+1)",
    "derivada parcial de x^2 y^3 respecto a y",
    "integral de x e^x dx", "integral de 1/x", "integral de sen(x)^2 dx", "integral de e^(-x^2) de -oo a oo",
    "integral de 1/x^2 de 1 a infinito", "integral de 1/x de 0 a 1", "integral de x^2 de 0 a 3",
    "integral de sin(x)/x de 0 a 1", "integral de e^(x^2) dx",
    "limite de sen(x)/x cuando x tiende a 0", "limite de 1/x cuando x tiende a 0",
    "limite de (1+1/n)^n cuando n tiende a infinito", "lim x->0+ ln(x)", "limite de sin(1/x) cuando x tiende a 0",
    "resuelve x^2 - 5x + 6 = 0", "resuelve x^2 + 1 = 0", "resuelve sen(x) = 1/2", "resuelve cos(x) = x",
    "x + y = 3; x - y = 1", "resuelve 2x + 3 > 7", "despeja y de 2x + 3y = 6",
    "transformada de laplace de t^2 e^(-t)", "transformada de laplace de sin(3t)", "laplace de u(t-2)",
    "inversa de laplace de 1/(s^2+4)", "transformada inversa de laplace de (s+1)/(s^2+3s+2)",
    "serie de fourier de x de -pi a pi 5 terminos", "serie de fourier de -1 si x<0, 1 si x>=0 de -pi a pi",
    "serie de fourier de x^2 de -1 a 1",
    "serie de taylor de e^x orden 5", "serie de taylor de ln(x) alrededor de 1 orden 4",
    "factoriza x^3 - 1", "factoriza 360", "expande (x+1)^5", "simplifica (x^2-1)/(x-1)",
    "fracciones parciales de 1/(x^2-1)", "suma de 1/n^2 desde n=1 hasta oo",
    "resuelve y'' + y = 0", "resuelve y' = y, y(0)=1",
    "determinante de [[1,2],[3,4]]", "inversa de [[1,2],[3,4]]", "mcd de 48 y 18", "es primo 97",
    "grafica tan(x) de -5 a 5", "grafica sin(x) y cos(x)", "grafica 1/x",
    "(2+3i)*(1-i)", "e^(i*pi)", "oo - oo",
    "Quien eres?", "Como te llamas?", "Funcion en Python", "hola tal",
    "resuelve y'' + 4y = 0, y(0)=1, y'(0)=0", "resuelve dy/dx = x*y", "√(x+1) derivada", "deriva √x",
    "integral de 1/(x^2+1) de -infinito a infinito", "integral de ln(x) de 0 a 1", "integral de tan(x) dx",
    "integral de 1/(x-2) de 0 a 3", "integral de x^2 sen(x) dx y grafica", "cuanto es 10/3", "2^0.5",
    "cuanto es -8^(1/3)", "raiz 4 de 81", "resuelve x^3 - 6x^2 + 11x - 6 = 0", "resuelve e^x = 5",
    "resuelve x^2 - 4 < 0", "limite de (x^2-1)/(x-1) cuando x tiende a 1", "limite de x sen(1/x) cuando x tiende a 0",
    "limite de e^x cuando x tiende a -infinito", "limite de (3x^2+1)/(x^2-5) cuando x tiende a infinito",
    "transformada de laplace de 1", "transformada de laplace de t cos(2t)", "transformada de laplace de delta(t)",
    "inversa de laplace de 1/s^3", "inversa de laplace de e^(-3s)/s", "inversa de laplace de 5/(s^2+2s+5)",
    "serie de fourier de abs(x) de -pi a pi", "serie de fourier de 1 si 0<x<pi, 0 si -pi<x<0 de -pi a pi 7 terminos",
    "transformada de fourier de e^(-x^2)", "grafica x^2 - 4 de -5 a 5", "grafica ln(x)", "grafica sqrt(x) de -4 a 9",
    "factoriza x^4 - 16", "simplifica sen(x)^2 + cos(x)^2", "inversa de [[2,1],[1,1]]", "mcm de 4, 6 y 10",
    "1e308 * 10", "oo/oo", "0^0", "log(0)", "sqrt(-1)", "tan(pi/2)",
]
for c in casos:
    t0 = time.perf_counter()
    det = parece_matematica(c)
    r = resolver(c) if det else None
    dt = (time.perf_counter() - t0) * 1000
    print("=" * 70)
    print(f">>> {c}   [detecta={det}  {dt:.0f} ms]")
    if r:
        print(r["texto"])
        if r["graficas"]:
            print(f"   [graficas: {len(r['graficas'])}  {len(r['graficas'][0])//1024} KB]")
