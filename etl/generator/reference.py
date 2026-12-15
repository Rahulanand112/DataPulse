"""Static reference data for the synthetic DataPulse source system.

All names (people, suppliers, brands, products) are invented combinations of common words.
The dataset is SYNTHETIC: it does not describe any real company, customer or product.
"""

from __future__ import annotations

# (state_code, state_name, region, cities, relative demand weight)
REGIONS: list[tuple[str, str, str, list[str], float]] = [
    ("DL", "Delhi", "North", ["New Delhi"], 7.0),
    ("HR", "Haryana", "North", ["Gurugram", "Faridabad"], 4.0),
    ("PB", "Punjab", "North", ["Ludhiana", "Amritsar"], 2.5),
    ("UP", "Uttar Pradesh", "North", ["Lucknow", "Noida", "Kanpur"], 7.5),
    ("RJ", "Rajasthan", "North", ["Jaipur", "Udaipur"], 3.5),
    ("KA", "Karnataka", "South", ["Bengaluru", "Mysuru"], 9.0),
    ("TN", "Tamil Nadu", "South", ["Chennai", "Coimbatore"], 7.0),
    ("KL", "Kerala", "South", ["Kochi", "Thiruvananthapuram"], 3.5),
    ("TG", "Telangana", "South", ["Hyderabad", "Warangal"], 6.0),
    ("AP", "Andhra Pradesh", "South", ["Visakhapatnam", "Vijayawada"], 3.5),
    ("MH", "Maharashtra", "West", ["Mumbai", "Pune", "Nagpur"], 12.0),
    ("GJ", "Gujarat", "West", ["Ahmedabad", "Surat"], 5.5),
    ("GA", "Goa", "West", ["Panaji"], 0.8),
    ("WB", "West Bengal", "East", ["Kolkata", "Siliguri"], 5.5),
    ("OR", "Odisha", "East", ["Bhubaneswar", "Cuttack"], 2.0),
    ("BR", "Bihar", "East", ["Patna", "Gaya"], 2.5),
    ("MP", "Madhya Pradesh", "Central", ["Indore", "Bhopal"], 3.5),
    ("CT", "Chhattisgarh", "Central", ["Raipur"], 1.2),
    ("AS", "Assam", "Northeast", ["Guwahati"], 1.5),
    ("ML", "Meghalaya", "Northeast", ["Shillong"], 0.4),
]

# (channel_code, channel_name, channel_category, base weight, weight growth per year)
CHANNELS: list[tuple[str, str, str, float, float]] = [
    ("APP", "Mobile App", "Online", 0.36, 0.06),
    ("WEB", "Website", "Online", 0.30, -0.03),
    ("MKT", "Partner Marketplace", "Marketplace", 0.18, 0.01),
    ("STORE", "Retail Store", "Offline", 0.11, -0.02),
    ("CALL", "Call Centre", "Offline", 0.05, -0.01),
]

# Category hierarchy: (category_id, name, parent_id, leaf price range INR or None, demand weight,
# first batch it appears in). Department > category (> sub-category).
CATEGORIES: list[tuple[str, str, str | None, tuple[int, int] | None, float, int]] = [
    ("CAT100", "Electronics", None, None, 0, 1),
    ("CAT110", "Mobiles & Tablets", "CAT100", None, 0, 1),
    ("CAT111", "Smartphones", "CAT110", (7999, 64999), 1.6, 1),
    ("CAT112", "Tablets", "CAT110", (9999, 49999), 0.5, 1),
    ("CAT120", "Computing", "CAT100", None, 0, 1),
    ("CAT121", "Laptops", "CAT120", (29999, 119999), 0.6, 1),
    ("CAT122", "Computer Accessories", "CAT120", (299, 4999), 1.4, 1),
    ("CAT130", "Audio", "CAT100", (499, 14999), 1.3, 1),
    ("CAT140", "Wearables", "CAT100", None, 0, 2),
    ("CAT141", "Smartwatches", "CAT140", (1999, 24999), 1.2, 2),
    ("CAT200", "Fashion", None, None, 0, 1),
    ("CAT210", "Men's Clothing", "CAT200", (399, 3499), 1.8, 1),
    ("CAT220", "Women's Clothing", "CAT200", (499, 4999), 2.0, 1),
    ("CAT230", "Footwear", "CAT200", (699, 5999), 1.3, 1),
    ("CAT300", "Home & Kitchen", None, None, 0, 1),
    ("CAT310", "Cookware", "CAT300", (399, 5999), 1.1, 1),
    ("CAT320", "Furniture", "CAT300", (2499, 29999), 0.5, 1),
    ("CAT330", "Home Decor", "CAT300", (249, 3999), 1.0, 1),
    ("CAT400", "Beauty & Personal Care", None, None, 0, 1),
    ("CAT410", "Skincare", "CAT400", (149, 2499), 1.5, 1),
    ("CAT420", "Grooming", "CAT400", (199, 2999), 1.0, 1),
    ("CAT500", "Books & Media", None, None, 0, 1),
    ("CAT510", "Fiction", "CAT500", (149, 799), 0.9, 1),
    ("CAT520", "Education", "CAT500", (249, 1999), 0.8, 1),
    ("CAT600", "Grocery", None, None, 0, 1),
    ("CAT610", "Staples", "CAT600", (59, 899), 2.2, 1),
    ("CAT620", "Beverages", "CAT600", (79, 699), 1.4, 1),
    ("CAT700", "Sports & Fitness", None, None, 0, 1),
    ("CAT710", "Fitness Equipment", "CAT700", (499, 24999), 0.6, 1),
    ("CAT720", "Outdoor Gear", "CAT700", (299, 7999), 0.6, 1),
]

PRODUCT_NOUNS: dict[str, list[str]] = {
    "CAT111": ["5G Smartphone", "Smartphone", "Phone Lite"],
    "CAT112": ["Tablet", "Tab Pro", "Kids Tablet"],
    "CAT121": ["Laptop", "Ultrabook", "Gaming Laptop"],
    "CAT122": ["Wireless Mouse", "Keyboard", "USB-C Hub", "Webcam"],
    "CAT130": ["Earbuds", "Headphones", "Bluetooth Speaker", "Soundbar"],
    "CAT141": ["Smartwatch", "Fitness Band"],
    "CAT210": ["Cotton Shirt", "Denim Jeans", "Kurta", "Polo T-Shirt"],
    "CAT220": ["Saree", "Kurti", "Maxi Dress", "Palazzo Set"],
    "CAT230": ["Running Shoes", "Sandals", "Sneakers", "Formal Shoes"],
    "CAT310": ["Pressure Cooker", "Non-stick Pan", "Kadai", "Tawa"],
    "CAT320": ["Study Table", "Bookshelf", "Office Chair", "Sofa"],
    "CAT330": ["Wall Clock", "Table Lamp", "Cushion Covers", "Photo Frame"],
    "CAT410": ["Face Wash", "Sunscreen", "Moisturiser", "Serum"],
    "CAT420": ["Trimmer", "Shaving Kit", "Hair Dryer", "Beard Oil"],
    "CAT510": ["Novel", "Short Stories", "Thriller"],
    "CAT520": ["Exam Guide", "Coding Handbook", "Workbook"],
    "CAT610": ["Basmati Rice", "Toor Dal", "Atta", "Cold-pressed Oil"],
    "CAT620": ["Green Tea", "Filter Coffee", "Fruit Juice", "Masala Chai"],
    "CAT710": ["Yoga Mat", "Dumbbell Set", "Treadmill", "Resistance Bands"],
    "CAT720": ["Backpack", "Camping Tent", "Cycling Helmet", "Water Bottle"],
}

BRANDS = ["Aarohi", "Zenivo", "Kosmik", "Nirvaan", "Trilok", "Voltix", "Urbanya", "Shaktiq", "Vistora",
          "Orbix", "Pulsar Lane", "Lumora", "Kavya", "Meghdoot", "Tarang", "Ekam", "Navya", "Sarthi"]

SUPPLIER_PREFIXES = ["Apex", "Bluewave", "Crescent", "Deccan", "Evergreen", "Falcon", "Ganga", "Horizon",
                     "Indus", "Jade", "Kaveri", "Lotus", "Meridian", "Nimbus", "Orchid", "Pinnacle",
                     "Quartz", "Saffron", "Teakwood", "Vertex", "Yamuna", "Zephyr"]
SUPPLIER_SUFFIXES = ["Traders", "Industries", "Distributors", "Exports", "Supplies", "Enterprises", "Manufacturing"]
SUPPLIER_COUNTRIES = [("India", 0.78), ("China", 0.1), ("Vietnam", 0.05), ("Germany", 0.04), ("Japan", 0.03)]

FIRST_NAMES = ["Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Krishna", "Ishaan", "Rohan",
               "Ananya", "Diya", "Aadhya", "Saanvi", "Pari", "Myra", "Anika", "Kavya", "Ira", "Meera",
               "Rahul", "Priya", "Neha", "Vikram", "Sneha", "Karthik", "Lakshmi", "Farhan", "Zoya", "Imran",
               "Harpreet", "Gurpreet", "Joseph", "Maria", "Arnav", "Tanvi", "Nikhil", "Pooja", "Deepak", "Divya"]
LAST_NAMES = ["Sharma", "Verma", "Iyer", "Reddy", "Nair", "Patel", "Shah", "Gupta", "Singh", "Kumar",
              "Das", "Banerjee", "Mukherjee", "Rao", "Menon", "Pillai", "Joshi", "Kulkarni", "Desai", "Mehta",
              "Khan", "Ansari", "Fernandes", "D'Souza", "Gill", "Sandhu", "Bose", "Chatterjee", "Naidu", "Hegde"]

SEGMENTS = [("Standard", 0.70), ("Premium", 0.18), ("Business", 0.12)]
SEGMENT_PROPENSITY = {"Standard": 1.0, "Premium": 1.8, "Business": 1.4}

# Seasonality multipliers by calendar month (festive Oct-Nov peak, soft Feb).
MONTH_SEASONALITY = {1: 0.88, 2: 0.82, 3: 0.95, 4: 0.9, 5: 0.92, 6: 0.94, 7: 0.98,
                     8: 1.06, 9: 1.04, 10: 1.32, 11: 1.38, 12: 1.15}
WEEKDAY_FACTOR = {0: 0.95, 1: 0.93, 2: 0.95, 3: 0.98, 4: 1.05, 5: 1.12, 6: 1.08}
# Approximate Diwali dates for the simulated years (sale window around them).
FESTIVAL_DATES = ["2024-11-01", "2025-10-21"]
