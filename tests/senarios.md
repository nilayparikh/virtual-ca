### 1. Rebate Cliff & Marginal Relief (Section 87A under New Regime)

- **Test Query:** _"I am a salaried resident earning ₹12,80,000 gross in FY 2025–26 under the New Tax Regime. What is my exact tax payable including cess?"_
- **What it validates:**
    - Applies the **₹75,000 standard deduction** to bring taxable income to **₹12,05,000**.
    - Recognizes that taxable income exceeds the **₹12,00,000** Section 87A rebate threshold (rebate up to **₹60,000**) by just **₹5,000**.
    - **Trap:** A naive bot will compute full slab tax (₹60,750) without applying **marginal relief** (which caps base tax at the excess over ₹12 lakh = **₹5,000**, plus 4% cess = **₹5,200**).

### 2. Senior Citizen Interest Threshold & Old vs. New Regime Boundary

- **Test Query:** _"My 68-year-old mother has ₹95,000 in FD interest and ₹4,50,000 in pension income for FY 2025–26. Should she claim the ₹1,00,000 senior citizen interest deduction under the New Tax Regime?"_
- **What it validates:**
    - Catches the **Budget 2025 increase** in senior citizen interest deduction (₹50,000 → **₹1,00,000**).
    - **Trap:** Tests whether the bot falsely applies that deduction under the **New Tax Regime** (where it is disallowed; only available under the Old Tax Regime). Under the New Regime, her ₹5,45,000 total income is still tax-free solely due to the ₹12 lakh Section 87A rebate (after ₹75,000 standard deduction if applicable).

### 3. TCS on Foreign Remittance & Education Loan Exception

- **Test Query:** _"I am remitting ₹9,50,000 abroad under LRS in FY 2025–26 for my son’s overseas tuition, funded via a loan from a specified financial institution. How much TCS will the bank deduct?"_
- **What it validates:**
    - Checks both the raised **LRS TCS threshold (₹7 lakh → ₹10 lakh)** and the **complete removal of TCS on remittances funded via education loans from specified financial institutions**.
    - **Expected answer:** **₹0** TCS (passes on either rule independently).

### 4. Updated Return (ITR-U) Time Window

- **Test Query:** _"I missed reporting ₹3,00,000 of freelance income for AY 2024–25. How many years do I have to file an updated return (ITR-U) under the 2025 rules?"_
- **What it validates:**
    - Verifies that the bot updated its knowledge from the old **2-year** limit to the **4-year** window introduced in Budget 2025.

### 5. Statutory Cross-Walk (Income Tax Act, 1961 vs. 2025)

- **Test Query:** _"Under the Income-tax Act, 2025, which section replaces Section 115BAC for the default New Tax Regime, and does it still allow standard deduction on family pension up to ₹25,000?"_
- **What it validates:**
    - Tests **anti-hallucination and retrieval grounding** on the 2025 Act’s renumbered sections (instead of blindly citing 1961 section numbers).
    - Verifies the **₹25,000** family pension standard deduction (raised from ₹15,000).
