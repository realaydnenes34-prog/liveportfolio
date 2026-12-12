# Raw portfolio transaction ledger (input to the Weighted Average Cost accounting engine)
RAW_PORTFOLIO_TRANSACTIONS = {
    # 1. IS PORTFOLIO SILVER FREE FUND (15 Buys, 1 Sell = 16 Transactions)
    "IOG": [
        {"Date": "2024-10-31", "Action": "BUY", "Quantity": 8.0, "Gross_Amount": 1.29, "Fee": 0.0, "TRY_Amount": 44.33, "Note": "8 units x 5.5410 TRY"},
        {"Date": "2024-11-06", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 0.16, "Fee": 0.0, "TRY_Amount": 5.37, "Note": "1 unit x 5.3693 TRY"},
        {"Date": "2024-11-19", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 0.44, "Fee": 0.0, "TRY_Amount": 15.22, "Note": "3 units x 5.0743 TRY"},
        {"Date": "2025-01-02", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 0.55, "Fee": 0.0, "TRY_Amount": 19.34, "Note": "4 units x 4.8354 TRY"},
        {"Date": "2025-04-07", "Action": "BUY", "Quantity": 18.0, "Gross_Amount": 2.56, "Fee": 0.0, "TRY_Amount": 97.41, "Note": "18 units x 5.4115 TRY"},
        {"Date": "2025-04-25", "Action": "BUY", "Quantity": 16.0, "Gross_Amount": 2.49, "Fee": 0.0, "TRY_Amount": 95.63, "Note": "16 units x 5.9771 TRY"},
        {"Date": "2025-06-11", "Action": "BUY", "Quantity": 14.0, "Gross_Amount": 2.40, "Fee": 0.0, "TRY_Amount": 94.37, "Note": "14 units x 6.7404 TRY"},
        {"Date": "2025-07-10", "Action": "BUY", "Quantity": 28.0, "Gross_Amount": 4.81, "Fee": 0.0, "TRY_Amount": 192.35, "Note": "28 units x 6.8695 TRY"},
        {"Date": "2025-07-22", "Action": "BUY", "Quantity": 19.0, "Gross_Amount": 3.45, "Fee": 0.0, "TRY_Amount": 139.36, "Note": "19 units x 7.3350 TRY"},
        {"Date": "2025-07-25", "Action": "BUY", "Quantity": 53.0, "Gross_Amount": 9.71, "Fee": 0.0, "TRY_Amount": 393.25, "Note": "53 units x 7.4198 TRY"},
        {"Date": "2025-08-15", "Action": "BUY", "Quantity": 68.0, "Gross_Amount": 12.23, "Fee": 0.0, "TRY_Amount": 499.66, "Note": "68 units x 7.3479 TRY"},
        {"Date": "2025-08-18", "Action": "BUY", "Quantity": 23.0, "Gross_Amount": 4.11, "Fee": 0.0, "TRY_Amount": 168.19, "Note": "23 units x 7.3125 TRY"},
        {"Date": "2025-09-30", "Action": "BUY", "Quantity": 111.0, "Gross_Amount": 24.26, "Fee": 0.0, "TRY_Amount": 1007.86, "Note": "111 units x 9.0798 TRY"},
        {"Date": "2025-10-06", "Action": "BUY", "Quantity": 114.0, "Gross_Amount": 25.31, "Fee": 0.0, "TRY_Amount": 1054.73, "Note": "114 units x 9.2520 TRY"},
        {"Date": "2025-10-08", "Action": "BUY", "Quantity": 321.0, "Gross_Amount": 72.01, "Fee": 0.0, "TRY_Amount": 3004.23, "Note": "321 units x 9.3590 TRY"},
        {"Date": "2026-01-07", "Action": "SELL", "Quantity": 801.0, "Gross_Proceeds": 278.22, "Fee": 19.18, "Fee_TRY": 825.64, "Fee_Type": "Withholding Tax", "TRY_Amount": 11671.98, "Note": "Gross: 11,671.98 TRY | Withholding Tax: -825.64 TRY"},
    ],

    # 2. YAPI KREDI GOLD FUND
    "YKT": [
        {"Date": "2024-10-31", "Action": "BUY", "Quantity": 114.0, "Gross_Amount": 1.46, "Fee": 0.0, "TRY_Amount": 49.97, "Note": "114 units x 0.4383 TRY"},
        {"Date": "2024-11-05", "Action": "BUY", "Quantity": 69.0, "Gross_Amount": 0.87, "Fee": 0.0, "TRY_Amount": 29.85, "Note": "69 units x 0.4325 TRY"},
        {"Date": "2024-11-19", "Action": "BUY", "Quantity": 46.0, "Gross_Amount": 0.57, "Fee": 0.0, "TRY_Amount": 19.62, "Note": "46 units x 0.4266 TRY"},
        {"Date": "2025-04-07", "Action": "BUY", "Quantity": 191.0, "Gross_Amount": 2.62, "Fee": 0.0, "TRY_Amount": 99.69, "Note": "191 units x 0.5219 TRY"},
        {"Date": "2025-04-15", "Action": "SELL", "Quantity": 420.0, "Gross_Proceeds": 6.25, "Fee": 0.07, "Fee_TRY": 2.52, "Fee_Type": "Withholding Tax", "TRY_Amount": 226.86, "Note": "Gross: 226.86 TRY | Withholding Tax: -2.52 TRY"},
    ],

    # 3. ISTANBUL PORTFOLIO BLOCKCHAIN FUND
    "IVY": [
        {"Date": "2024-11-04", "Action": "BUY", "Quantity": 17.0, "Gross_Amount": 1.43, "Fee": 0.0, "TRY_Amount": 49.22, "Note": "17 units x 2.8954 TRY"},
        {"Date": "2024-11-19", "Action": "BUY", "Quantity": 9.0, "Gross_Amount": 0.85, "Fee": 0.0, "TRY_Amount": 29.49, "Note": "9 units x 3.2769 TRY"},
        {"Date": "2025-05-02", "Action": "SELL", "Quantity": 26.0, "Gross_Proceeds": 2.44, "Fee": 0.02, "Fee_TRY": 0.62, "Fee_Type": "Withholding Tax", "TRY_Amount": 84.85, "Note": "Gross: 84.85 TRY | Withholding Tax: -0.62 TRY"},
    ],

    # 4. YAPI KREDI KOC HOLDING EQUITY FUND
    "YAS": [
        {"Date": "2024-11-04", "Action": "BUY", "Quantity": 6.0, "Gross_Amount": 1.96, "Fee": 0.0, "TRY_Amount": 67.41, "Note": "6 units x 11.2342 TRY"},
        {"Date": "2024-11-19", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 0.71, "Fee": 0.0, "TRY_Amount": 24.44, "Note": "2 units x 12.2191 TRY"},
        {"Date": "2025-03-28", "Action": "SELL", "Quantity": 8.0, "Gross_Proceeds": 2.77, "Fee": 0.0, "TRY_Amount": 95.66, "Note": "Full Sell: 95.66 TRY (0% Withholding Tax)"},
    ],

    # 5. IS PORTFOLIO FOREIGN EQUITY FUND
    "TMG": [
        {"Date": "2024-12-06", "Action": "BUY", "Quantity": 18.0, "Gross_Amount": 0.42, "Fee": 0.0, "TRY_Amount": 14.52, "Note": "18 units x 0.8065 TRY"},
        {"Date": "2024-12-09", "Action": "BUY", "Quantity": 61.0, "Gross_Amount": 1.42, "Fee": 0.0, "TRY_Amount": 49.22, "Note": "61 units x 0.8070 TRY"},
        {"Date": "2025-01-30", "Action": "SELL", "Quantity": 79.0, "Gross_Proceeds": 1.80, "Fee": 0.0, "TRY_Amount": 62.46, "Note": "Full Sell: 62.46 TRY"},
    ],

    # 6. CAGDAS CAM INDUSTRY (BIST)
    "CGCAM.IS": [
        {"Date": "2024-12-12", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 2.29, "Fee": 0.0, "Fee_TRY": 0.03, "Fee_Type": "BIST Commission & Tax", "TRY_Amount": 80.04, "Note": "IPO Allocation: 4 shares x 20.00 TRY (+0.03 TRY Comm.)"},
        {"Date": "2024-12-19", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 1.52, "Fee": 0.01, "Fee_TRY": 0.53, "Fee_Type": "Instant Cash & Commission", "TRY_Amount": 52.70, "Note": "2 shares Sell | Instant Cash Fee: -0.51 TRY"},
        {"Date": "2024-12-30", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 1.00, "Fee": 0.00, "Fee_TRY": 0.18, "Fee_Type": "Instant Cash & Commission", "TRY_Amount": 35.05, "Note": "1 share Sell | Instant Cash Fee: -0.17 TRY"},
        {"Date": "2025-03-03", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 0.74, "Fee": 0.00, "TRY_Amount": 26.30, "Note": "1 share Sell (Commission-free)"},
    ],

    # 7. AK PORTFOLIO US EQUITY FUND
    "AFA": [
        {"Date": "2024-12-13", "Action": "BUY", "Quantity": 27.0, "Gross_Amount": 0.56, "Fee": 0.0, "TRY_Amount": 19.39, "Note": "27 units x 0.7182 TRY"},
        {"Date": "2024-12-20", "Action": "BUY", "Quantity": 70.0, "Gross_Amount": 1.41, "Fee": 0.0, "TRY_Amount": 49.68, "Note": "70 units x 0.7096 TRY"},
        {"Date": "2025-01-02", "Action": "BUY", "Quantity": 27.0, "Gross_Amount": 0.55, "Fee": 0.0, "TRY_Amount": 19.29, "Note": "27 units x 0.7145 TRY"},
        {"Date": "2025-02-04", "Action": "BUY", "Quantity": 82.0, "Gross_Amount": 1.66, "Fee": 0.0, "TRY_Amount": 59.72, "Note": "82 units x 0.7283 TRY"},
        {"Date": "2025-04-03", "Action": "BUY", "Quantity": 178.0, "Gross_Amount": 3.32, "Fee": 0.0, "TRY_Amount": 125.94, "Note": "178 units x 0.7075 TRY"},
        {"Date": "2025-04-07", "Action": "BUY", "Quantity": 309.0, "Gross_Amount": 5.26, "Fee": 0.0, "TRY_Amount": 200.00, "Note": "309 units x 0.6472 TRY"},
        {"Date": "2025-04-17", "Action": "BUY", "Quantity": 147.0, "Gross_Amount": 2.60, "Fee": 0.0, "TRY_Amount": 99.42, "Note": "147 units x 0.6763 TRY"},
        {"Date": "2025-04-25", "Action": "BUY", "Quantity": 158.0, "Gross_Amount": 2.85, "Fee": 0.0, "TRY_Amount": 109.68, "Note": "158 units x 0.6941 TRY"},
        {"Date": "2025-05-20", "Action": "BUY", "Quantity": 151.0, "Gross_Amount": 3.06, "Fee": 0.0, "TRY_Amount": 118.95, "Note": "151 units x 0.7878 TRY"},
        {"Date": "2025-06-11", "Action": "BUY", "Quantity": 225.0, "Gross_Amount": 4.59, "Fee": 0.0, "TRY_Amount": 180.28, "Note": "225 units x 0.8012 TRY"},
        {"Date": "2025-07-25", "Action": "BUY", "Quantity": 455.0, "Gross_Amount": 9.87, "Fee": 0.0, "TRY_Amount": 399.40, "Note": "455 units x 0.8778 TRY"},
        {"Date": "2025-08-18", "Action": "BUY", "Quantity": 111.0, "Gross_Amount": 2.44, "Fee": 0.0, "TRY_Amount": 99.83, "Note": "111 units x 0.8993 TRY"},
        {"Date": "2025-08-27", "Action": "BUY", "Quantity": 334.0, "Gross_Amount": 7.32, "Fee": 0.0, "TRY_Amount": 300.34, "Note": "334 units x 0.8992 TRY"},
        {"Date": "2025-09-25", "Action": "SELL", "Quantity": 1137.0, "Gross_Proceeds": 26.59, "Fee": 0.90, "Fee_TRY": 37.28, "Fee_Type": "Withholding Tax", "TRY_Amount": 1049.92, "Note": "1st Partial Sell (50%): 1,049.92 TRY | Tax: -37.28 TRY"},
        {"Date": "2025-10-02", "Action": "SELL", "Quantity": 1137.0, "Gross_Proceeds": 26.99, "Fee": 0.31, "Fee_TRY": 12.90, "Fee_Type": "Withholding Tax", "TRY_Amount": 1067.73, "Note": "2nd Sell (Remaining 50%): 1,067.73 TRY | Tax: -12.90 TRY"},
    ],

    # 8. HSBC ABSOLUTE RETURN EQUITY FUND
    "HMG": [
        {"Date": "2025-01-10", "Action": "BUY", "Quantity": 6914.0, "Gross_Amount": 8.46, "Fee": 0.0, "TRY_Amount": 299.96, "Note": "6,914 units x 0.0434 TRY"},
        {"Date": "2025-02-10", "Action": "BUY", "Quantity": 6487.0, "Gross_Amount": 8.33, "Fee": 0.0, "TRY_Amount": 299.98, "Note": "6,487 units x 0.0462 TRY"},
        {"Date": "2025-04-17", "Action": "BUY", "Quantity": 3062.0, "Gross_Amount": 3.93, "Fee": 0.0, "TRY_Amount": 149.96, "Note": "3,062 units x 0.0490 TRY"},
        {"Date": "2025-04-24", "Action": "BUY", "Quantity": 4037.0, "Gross_Amount": 5.21, "Fee": 0.0, "TRY_Amount": 200.00, "Note": "4,037 units x 0.0495 TRY"},
        {"Date": "2025-04-25", "Action": "BUY", "Quantity": 10073.0, "Gross_Amount": 13.01, "Fee": 0.0, "TRY_Amount": 499.96, "Note": "10,073 units x 0.0496 TRY"},
        {"Date": "2025-06-24", "Action": "SELL", "Quantity": 10000.0, "Gross_Proceeds": 13.52, "Fee": 0.0, "TRY_Amount": 505.13, "Note": "1st Partial Sell (10,000 units = 32.71%)"},
        {"Date": "2025-07-07", "Action": "SELL", "Quantity": 20573.0, "Gross_Proceeds": 28.10, "Fee": 0.0, "TRY_Amount": 1051.49, "Note": "2nd Sell (Remaining 20,573 units)"},
    ],

    # 9. HSBC MONEY MARKET FUND
    "HSL": [
        {"Date": "2025-04-18", "Action": "BUY", "Quantity": 8.0, "Gross_Amount": 50.43, "Fee": 0.0, "TRY_Amount": 1926.43, "Note": "8 units x 240.8033 TRY"},
        {"Date": "2025-04-22", "Action": "BUY", "Quantity": 8.0, "Gross_Amount": 50.62, "Fee": 0.0, "TRY_Amount": 1937.59, "Note": "8 units x 242.1987 TRY"},
        {"Date": "2025-04-24", "Action": "BUY", "Quantity": 26.0, "Gross_Amount": 164.49, "Fee": 0.0, "TRY_Amount": 6313.22, "Note": "26 units x 242.8162 TRY"},
        {"Date": "2025-05-08", "Action": "BUY", "Quantity": 12.0, "Gross_Amount": 76.75, "Fee": 0.0, "TRY_Amount": 2966.56, "Note": "12 units x 247.2131 TRY"},
        {"Date": "2025-05-14", "Action": "BUY", "Quantity": 11.0, "Gross_Amount": 70.72, "Fee": 0.0, "TRY_Amount": 2740.30, "Note": "11 units x 249.1178 TRY"},
        {"Date": "2025-06-10", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 32.89, "Fee": 0.0, "TRY_Amount": 1289.94, "Note": "5 units x 257.9887 TRY"},
        {"Date": "2025-07-21", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 6.74, "Fee": 0.0, "TRY_Amount": 271.71, "Note": "1 unit x 271.7117 TRY"},
        {"Date": "2025-08-14", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 13.69, "Fee": 0.0, "TRY_Amount": 558.63, "Note": "2 units x 279.3153 TRY"},
        {"Date": "2025-09-17", "Action": "SELL", "Quantity": 73.0, "Gross_Proceeds": 543.45, "Fee": 11.59, "Fee_TRY": 478.55, "Fee_Type": "Withholding Tax", "TRY_Amount": 21188.02, "Note": "Gross: 21,188.02 TRY | Withholding Tax: -478.55 TRY"},
    ],

    # 10. TURKISH MINT GOLD CERTIFICATE (0.01g Gold)
    "ALTIN.IS": [
        {"Date": "2025-04-24", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 3.72, "Fee": 0.0, "TRY_Amount": 142.95, "Note": "3 units x 47.65 TRY"},
        {"Date": "2025-04-25", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1.19, "Fee": 0.0, "TRY_Amount": 45.82, "Note": "1 unit x 45.82 TRY"},
        {"Date": "2025-05-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1.17, "Fee": 0.0, "TRY_Amount": 44.92, "Note": "1 unit x 44.92 TRY"},
        {"Date": "2025-05-08", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1.22, "Fee": 0.0, "TRY_Amount": 47.08, "Note": "1 unit x 47.08 TRY"},
        {"Date": "2025-05-14", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1.14, "Fee": 0.0, "TRY_Amount": 44.14, "Note": "1 unit x 44.14 TRY"},
        {"Date": "2025-05-15", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 3.32, "Fee": 0.0, "TRY_Amount": 128.61, "Note": "3 units x 42.87 TRY"},
        {"Date": "2025-06-10", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1.20, "Fee": 0.0, "TRY_Amount": 47.07, "Note": "1 unit x 47.07 TRY"},
        {"Date": "2025-06-24", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1.20, "Fee": 0.0, "TRY_Amount": 47.76, "Note": "1 unit x 47.76 TRY"},
        {"Date": "2025-07-07", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 5.84, "Fee": 0.0, "TRY_Amount": 232.60, "Note": "5 units x 46.52 TRY"},
        {"Date": "2025-07-09", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 2.31, "Fee": 0.0, "TRY_Amount": 92.32, "Note": "2 units x 46.16 TRY (Limit)"},
        {"Date": "2025-08-14", "Action": "BUY", "Quantity": 6.0, "Gross_Amount": 7.00, "Fee": 0.0, "TRY_Amount": 285.90, "Note": "6 units x 47.65 TRY (Limit)"},
        {"Date": "2025-09-18", "Action": "SELL", "Quantity": 25.0, "Gross_Proceeds": 36.31, "Fee": 0.44, "Fee_TRY": 18.25, "Fee_Type": "Instant Cash & Commission", "TRY_Amount": 1430.00, "Note": "Gross: 1,448.25 TRY | Instant Cash Fee: -18.25 TRY"},
    ],

    # 11. COCA-COLA ICECEK
    "CCOLA.IS": [
        {"Date": "2025-06-24", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 12.21, "Fee": 0.0, "TRY_Amount": 484.00, "Note": "10 shares x 48.40 TRY"},
        {"Date": "2025-07-07", "Action": "BUY", "Quantity": 15.0, "Gross_Amount": 19.48, "Fee": 0.0, "TRY_Amount": 776.25, "Note": "15 shares x 51.75 TRY"},
        {"Date": "2025-07-09", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 2.50, "Fee": 0.0, "TRY_Amount": 99.64, "Note": "2 shares x 49.82 TRY (Limit)"},
        {"Date": "2025-08-14", "Action": "BUY", "Quantity": 12.0, "Gross_Amount": 14.73, "Fee": 0.0, "TRY_Amount": 601.20, "Note": "12 shares x 50.10 TRY (Limit)"},
        {"Date": "2026-01-14", "Action": "SELL", "Quantity": 39.0, "Gross_Proceeds": 62.57, "Fee": 0.0, "TRY_Amount": 2550.60, "Note": "Full Sell: 39 shares x 65.40 TRY = 2,550.60 TRY"},
    ],

    # 12. PHYSICAL GOLD (GRAM)
    "GC=F": [
        {"Date": "2025-05-22", "Action": "BUY", "Quantity": 13.15, "Gross_Amount": 1354.0, "Fee": 0.0, "Note": "Physical Gold Buy (13.15 Grams)"},
        {"Date": "2026-04-29", "Action": "SELL", "Quantity": 13.15, "Gross_Proceeds": 1920.0, "Fee": 0.0, "Note": "Physical Gold Full Sell"},
    ],

    # 13. GRID - NASDAQ CLEAN EDGE SMART GRID ETF
    "GRID": [
        {"Date": "2026-01-26", "Action": "BUY", "Quantity": 2.524859813, "Gross_Amount": 405.24, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "US Equity Buy ($1.50 Comm.)"},
        {"Date": "2026-02-05", "Action": "BUY", "Quantity": 1.200408824, "Gross_Amount": 198.49, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "US Equity Buy ($1.50 Comm.)"},
        {"Date": "2026-03-04", "Action": "BUY", "Quantity": 0.866493185, "Gross_Amount": 148.51, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "US Equity Buy ($1.50 Comm.)"},
        {"Date": "2026-03-31", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.37, "Fee": 0.0, "Note": "Cash Dividend"},
        {"Date": "2026-04-07", "Action": "BUY", "Quantity": 0.599059633, "Gross_Amount": 98.87, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "US Equity Buy ($1.50 Comm.)"},
        {"Date": "2026-05-15", "Action": "BUY", "Quantity": 2.084745762, "Gross_Amount": 398.52, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "US Equity Buy ($1.50 Comm.)"},
        {"Date": "2026-05-18", "Action": "SELL", "Quantity": 1.318426326, "Gross_Proceeds": 249.99, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "Partial Sell ($1.50 Comm.)"},
        {"Date": "2026-07-01", "Action": "DRIP", "Quantity": 0.019026478, "Dividend": 3.60, "Fee": 0.0, "Note": "Dividend Reinvestment (DRIP - $0 Comm.)"},
        {"Date": "2026-08-11", "Action": "SELL", "Quantity": 1.6055168, "Gross_Proceeds": 301.49, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "Partial Sell ($1.50 Comm.)"},
        {"Date": "2026-09-30", "Action": "DRIP", "Quantity": 0.006980331, "Dividend": 1.24, "Fee": 0.0, "Note": "Dividend Reinvestment (DRIP - $0 Comm. @ $177.65)"},
        {"Date": "2026-11-05", "Action": "BUY", "Quantity": 0.979828416, "Gross_Amount": 148.93, "Fee": 1.50, "Fee_Type": "US Brokerage Commission", "Note": "US Equity Buy ($1.50 Comm.)"},
    ],

    # 14. ASELSAN
    "ASELS.IS": [
        {"Date": "2026-07-08", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 16.17, "Fee": 0.0, "TRY_Amount": 758.00, "Note": "2 shares x 379.00 TRY"},
        {"Date": "2026-07-09", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 7.72, "Fee": 0.0, "TRY_Amount": 361.50, "Note": "1 share x 361.50 TRY"},
        {"Date": "2026-09-17", "Action": "SELL", "Quantity": 3.0, "Gross_Proceeds": 24.31, "Fee": 0.0, "TRY_Amount": 1139.25, "Note": "Full Sell: 3 shares x 379.75 TRY (Commission-free)"},
    ],

    # 15. PUSULA PORTFOLIO EQUITY FUND
    "PPS": [
        {"Date": "2026-08-28", "Action": "BUY", "Quantity": 352.0, "Gross_Amount": 30.60, "Fee": 0.0, "TRY_Amount": 1444.47, "Note": "352 units x 4.103595 TRY"},
        {"Date": "2026-09-07", "Action": "SELL", "Quantity": 352.0, "Gross_Proceeds": 20.95, "Fee": 0.0, "TRY_Amount": 992.16, "Note": "Full Sell: 352 units x 2.818639 TRY"},
    ],

    # 16. BROKERAGE CASH YIELD - USD & TRY
    "USD_NEMA": [
        {"Date": "2026-04-30", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.04, "Fee": 0.0, "Note": "Apr 2026 USD Cash Yield (3% APY)"},
        {"Date": "2026-05-29", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.33, "Fee": 0.0, "Note": "May 2026 USD Cash Yield (3% APY)"},
        {"Date": "2026-08-27", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.025, "Fee": 0.005, "Fee_TRY": 0.24, "Fee_Type": "Withholding Tax", "TRY_Amount": 1.12, "Note": "TRY Fund Yield: Gross 1.36 TRY | Tax: -0.24 TRY | Net: 1.12 TRY"},
        {"Date": "2026-08-31", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.06, "Fee": 0.0, "Note": "Aug 2026 USD Cash Yield (3% APY)"},
    ],
}
