"""Works out a tender's state from place names. Places that exist in two states are left out."""
import re

PLACES = {
    "Andhra Pradesh": "andhra pradesh|visakhapatnam|vizag|vijayawada|amaravati|tirupati|guntur|nellore|kurnool|simhadri",
    "Arunachal Pradesh": "arunachal|itanagar|tawang|nacho",
    "Assam": "assam|guwahati|dibrugarh|silchar|jorhat|tezpur|bongaigaon|numaligarh|digboi",
    "Bihar": "bihar|patna|gaya|muzaffarpur|bhagalpur|barauni|barh|kahalgaon|darbhanga",
    "Chandigarh": "chandigarh",
    "Chhattisgarh": "chhattisgarh|raipur|bhilai|korba|lara|sipat",
    "Delhi": "delhi|bijwasan",
    "Goa": "goa|panaji|vasco",
    "Gujarat": "gujarat|ahmedabad|surat|vadodara|rajkot|kandla|bhuj|jamnagar|gandhinagar|chotila|kadana|gift city",
    "Haryana": "haryana|faridabad|gurugram|gurgaon|panipat|ambala|hisar|rohtak",
    "Himachal Pradesh": "himachal|shimla|kullu|manali|dharamshala",
    "Jammu & Kashmir": "jammu|kashmir|srinagar|udhampur",
    "Jharkhand": "jharkhand|ranchi|jamshedpur|dhanbad|bokaro|karanpura|mahagama",
    "Karnataka": "karnataka|bengaluru|bangalore|mysuru|mysore|mangalore|mangaluru|hubli|hassan|kudgi|kaiga",
    "Kerala": "kerala|kochi|cochin|thiruvananthapuram|trivandrum|kozhikode|kattappana|kazhakuttam",
    "Ladakh": "ladakh|leh|kargil",
    "Madhya Pradesh": "madhya pradesh|bhopal|indore|jabalpur|gwalior|bina|vindhyachal|gadarwara|khargone|singrauli",
    "Maharashtra": "maharashtra|mumbai|pune|nagpur|nashik|nasik|solapur|mouda|tarapur|trombay",
    "Manipur": "manipur|imphal",
    "Meghalaya": "meghalaya|shillong",
    "Mizoram": "mizoram|aizawl",
    "Nagaland": "nagaland|kohima|dimapur",
    "Odisha": "odisha|orissa|bhubaneswar|cuttack|paradip|rourkela|talcher|darlipali|koraput",
    "Puducherry": "puducherry|pondicherry",
    "Punjab": "punjab|ludhiana|amritsar|jalandhar|patiala|bathinda|hoshiarpur|nangal",
    "Rajasthan": "rajasthan|jaipur|jodhpur|udaipur|ajmer|bikaner|kota|rawatbhata",
    "Sikkim": "sikkim|gangtok",
    "Tamil Nadu": "tamil ?nadu|chennai|coimbatore|madurai|tiruchirappalli|trichy|avadi|kalpakkam|kudankulam|ennore",
    "Telangana": "telangana|hyderabad|secunderabad|warangal|ramagundam",
    "Tripura": "tripura|agartala",
    "Uttar Pradesh": "uttar pradesh|lucknow|kanpur|varanasi|prayagraj|allahabad|noida|ghaziabad|agra|meerut|gorakhpur|"
                     "unchahar|dadri|rihand|tanda|mathura",
    "Uttarakhand": "uttarakhand|dehradun|haridwar|roorkee|rishikesh",
    "West Bengal": "west bengal|kolkata|haldia|howrah|durgapur|asansol|siliguri|farakka|purba medinipur|suri|kharagpur",
}


def states_in(text):
    return ", ".join(state for state, places in PLACES.items() if re.search(rf"\b(?:{places})\b", text or "", re.I))


def find_state(t):
    """Returns (state, basis). basis is 'work', 'office', or None when the state is not known."""
    if t.get("state"):
        return t["state"], "work"
    for text in (t["title"], t.get("project")):
        if states_in(text):
            return states_in(text), "work"
    for text in t.get("offices", ()):  # most specific office first
        if states_in(text):
            return states_in(text), "office"
    return None, None
