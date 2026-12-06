TENDER ALERTS: KAISE CHALAYEIN
==============================

1. SIRF APNE COMPUTER PAR
   start.bat par double-click karein.
   Dashboard: http://localhost:8765
   Backend:   http://localhost:8765/backend

2. CLIENT KO LINK DENA HO
   live_link.bat par double-click karein. Window mein jo link aaye, client ko bhejein.
   Dobara chalane par link badal jata hai.

   Dono mein kaali window khuli rakhein. Window band hui to checking, alerts aur link bhi band.

3. EMAIL LOGIN AUR ALERTS (ek baar karna hai)
   Backend page kholein aur wahan ke 3 step poore karein.
   Tab tak client ka user name "client" hai, aur password settings.json mein client_password hai.

   GOOGLE SE LOGIN (Gmail / Google account)
   Backend page par "Google login" ke steps poore karke Client ID save karein.
   Dhyan dein: Google sirf un links par login chalata hai jo Google Cloud mein
   "Authorized JavaScript origins" mein likhe hon. live_link.bat har baar naya link deta hai,
   isliye naya link Google Cloud mein add karna padega (ya apna pakka domain lein).
   Google login se sirf login hota hai. Alerts ke email bhejne ke liye step 3 bhi chahiye.

4. KUCH GALAT LAGE TO
   Backend page dekhein. Wahan likha hai kaunsi website chal rahi hai aur kaunsi band hai.

IN FILES KO KISI KO NA BHEJEIN
   settings.json   (isme password hain)
   tenders.db      (isme login karne walon ke email hain)
