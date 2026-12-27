# EPspot för Home Assistant 0.4.0

Inofficiell integration för ett konto. Bygger på observerade svar från webbappen. API:t kan ändras. Kontrollera tillåten användning med EPspot. Behåll tillgång till EPspot-appen. En start kan medföra kostnad.

## Installation

1. Kopiera mappen `custom_components/epspot` till `/config/custom_components/epspot` och starta om Home Assistant.
2. Lägg till **EPspot (unofficial)** under Enheter och tjänster. Ange egna konto- och anläggningsuppgifter. Lista ett uttag per rad, exempelvis `P001=000-000-001`. Använd bara uttag du har rätt att använda.
3. Kontrollera uttagen med `epspot.verify_outlets` innan du aktiverar styrning. Kontrollera alltid platsen innan du godkänner laddning.
4. Exemplen i `examples/` är valfria. Byt ut `example_car_*`, `notify.mobile_app_your_phone` och `/lovelace/charging` mot dina egna entiteter och sökvägar. Lägg aldrig upp kontouppgifter eller Home Assistants lagringsfiler.

Skriptet `install.sh` är endast för uppgradering från 0.2.1. Ta backup först och kör `sh install.sh && ha core check` i den uppackade katalogen. Starta om Core om kontrollen lyckas.

## Kontohistorik

Statistiken gäller alla avslutade CHARGE-sessioner på kontot och använder sluttid i Home Assistants tidszon. Sätt tidszonen till Europe/Stockholm. En laddning över ett månadsskifte hamnar helt i slutmånaden. Positiv energi räknas vid antal och snitt. Alla avgifter ingår i totalsumman. Kostnad hämtas från debitedCostSum och avrundas till ören per session. Historik från före första tillgängliga posten och luckor i EPspots svar kan saknas. Inga extra API-anrop behövs.

Historiken sparas i HA:s lokala lagring per integrationspost med sessions-ID, sluttid, energi och kostnad. Den uppdateras efter lyckad historikhämtning. Samma ID ersätts vid rättelse. Att ta bort integrationsposten tar bort dess lokala historik. Om API:t ger färre poster behålls äldre lokala poster. En saknad eller felaktig kostnad eller energi pausar statistikuppdateringen.

Rapporten går till notify.mobile_app_your_phone kl. 08 första dagen i månaden. Försök görs på hel timme resten av dagen och vid omstart efter 08 om rapporten saknas. Historiken ska vara yngre än 30 minuter. Hjälparen sparar rapportmånaden efter lyckat notisanrop. Tryck på notisen för att öppna bilvyn. Kör inte åtgärderna manuellt eftersom det hoppar över tidsvillkoren.

## Befintlig laddningsnotis och säkerhetskontroller

- Laddningsnotisen väntar 12 sekunder och ger Kia upp till ytterligare 75 sekunder att rapportera hemmaläge, ansluten kabel, avstängd laddning och batterinivå under AC-gränsen. En ny läsning av garaget görs via `epspot.check_connection`.
- En direktknapp kräver exakt ett uttag med kabel utan session och en observerad övergång från ledigt till anslutet. Två lyckade avläsningar får ha högst 100 sekunders mellanrum. Övergången måste ha upptäckts mellan 90 sekunder före och 120 sekunder efter Kia-händelsen. Tiden gäller observationen, inte den exakta inkopplingen. Redan anslutna uttag efter omstart, flera kandidater eller osäker data ger bara en genväg till laddplatserna och Ignorera. En känd frånkopplad station med STATUS_CONTACT_LOST ger ingen kandidat men hindrar inte förslag för andra platser.
- Notisen är giltig i fem minuter. Vid bekräftelse kontrolleras bilvillkoren, garaget, samma observerade anslutning, kontots öppna sessioner och det individuella uttagets status. Urkoppling som observerats av integrationen bryter kontinuiteten. Ett kabelbyte mellan avläsningar kan missas. EPspot kan inte identifiera vilken bil som är ansluten. Det finns ingen automatisk start eller stopp.
- Manuella dashboardanrop behåller tidigare fält och individuella kontroller. Garage, namn, ID, kabel, tillgänglighet och statusrapportens ålder på högst fem minuter kontrolleras vid start i garageläge. V3 lägger till ett valfritt anslutnings-ID. Start och stopp sker ett i taget. Ny start spärras i 60 sekunder efter ett skrivförsök. Ett direkt stopp tillåts för en entydigt verifierad, stoppbar egen session med status ACTIVE eller WAITING_FOR_ACTIVATION. Samma stopp spärras i 60 sekunder. Spärrar och observationer finns i minnet och återställs vid omladdning.
- Inga automatiska omförsök av start eller stopp. Vid timeout kontrollerar integrationen status genom läsning. Kontrollera själv i EPspot-appen om resultatet är osäkert.
- Normalt kontrolleras sessioner och garage varje minut, historik var 15:e minut. Utan garage-ID hämtas individuella uttag var femte minut och direktknappen i v3 är avstängd. Fel skjuter upp nya läsförsök i respektive flöde med 1, 2, 4, 8 och upp till 15 minuter, eller längre vid numeriskt Retry-After. Återförsök sker vid nästa uppdatering efter väntetiden. Sessionsfel pausar all schemalagd hämtning. En nekad läsning med HTTP 401 förnyar inloggningen en gång. Vid tillfälligt historikfel ligger senaste lyckade historik kvar i minnet. Saknade mätvärden kan visas som okända.
- **API status** visar online, degraded vid delvis fel, offline vid sessionsfel och auth_error vid nekad inloggning. Home Assistant kan också göra integrationen otillgänglig vid krav på ny inloggning. **Last session update** och **Last garage update** visar senaste lyckade läsningar. **Response time** avser sessionerna i millisekunder inklusive eventuell inloggning. **Consecutive errors** är högsta antalet läsfel i följd för något av de tre flödena. **Monitored outlets** är antalet konfigurerade platser.

## Testning

Kör `python3 -m unittest discover -s tests -v` med aiohttp, PyYAML och Jinja2. Testerna använder syntetiska data, en förenklad Home Assistant-koordinator och lokalt renderade mallar. De utför inga nätverksanrop och ersätter inte test på din installation.
