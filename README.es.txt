Supervisa tu inversor solar Deye directamente en tu red local — sin cuenta en la nube y sin depender de Internet.

Esta app se comunica con el registrador de datos Wi-Fi Solarman mediante el protocolo SolarmanV5 en el puerto TCP 8899 y lee tu inversor cada 60 segundos (ajustable).

MODELOS COMPATIBLES
- Microinversor Deye 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Microinversor Deye 4 MPPT (SUN2000G3)
- Inversor string Deye (monofásico, 2 o 4 MPPT)
- Inversor híbrido Deye con batería (monofásico)
- Inversor híbrido Deye trifásico SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Inversor híbrido Deye trifásico de alta tensión SG01HP3 (SUN-5K a SUN-25K-SG01HP3-EU)
- SOFAR G3 híbrido trifásico (ESI-T1 / HYD-3PH), beta, con el controlador aparte Inversor SOFAR

REQUISITOS
- Homey Pro (firmware 13.0 o posterior)
- Registrador de datos Wi-Fi Solarman conectado a tu red local
- Puerto TCP 8899 accesible desde Homey (sin bloqueo de un cortafuegos)

DATOS DISPONIBLES
Según el modelo:
- Potencia de salida AC en tiempo real (W)
- Potencia, tensión y corriente por string FV (PV1–PV4)
- Tensión, corriente y frecuencia de la red
- Temperatura del inversor
- Producción diaria y total (kWh)
- Potencia de carga y descarga, tensión, corriente y estado de carga de la batería (modelos híbridos)
- Potencia y energía importada / exportada a la red (modelos híbridos)
- Consumo de la casa (modelos híbridos)
- Estado de fallo / alarma

HOMEY ENERGY
Totalmente integrado con Homey Energy. Los inversores híbridos crean tres dispositivos — inversor, batería y medidor de red — para que la producción solar, la carga/descarga de la batería y la importación/exportación de red aparezcan cada una correctamente en el panel de Energy.

FLOWS
Disparadores para el inicio/fin de la producción solar, la carga/descarga de la batería, la importación/exportación de red, el corte/la vuelta de la red, fallos nuevos, el logger desconectado/conectado y cada actualización de datos, además de condiciones para fallos, nivel y carga de la batería, exportación y producción.

EMPAREJAMIENTO
1. Abre Homey y añade un dispositivo nuevo (Inversor Deye, o Inversor SOFAR para SOFAR)
2. Deja vacío el campo IP para encontrar automáticamente los loggers de tu red, o escribe la dirección IP
3. El número de serie del logger se detecta automáticamente (o escríbelo desde la etiqueta)
4. El modelo de inversor se detecta automáticamente — confírmalo o cámbialo
5. Las capabilities se configuran automáticamente para tu modelo

NOTAS
- Solo comunicación local — no hace falta la nube de Deye ni SolarmanCloud. La app y la nube de Solarman siguen funcionando en paralelo.
- La búsqueda automática usa un broadcast UDP en el puerto 48899 (protocolo de descubrimiento de Solarman).
- Los inversores string y los microinversores se apagan de noche: es normal, no se muestra como error, y los valores diarios pueden ponerse a 0 a medianoche.
- Definiciones de inversores basadas en el proyecto de código abierto home_assistant_solarman.
