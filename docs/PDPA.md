# Malaysia personal data protection

This is an engineering note, not legal advice. Ask qualified Malaysian counsel how the law and current regulator guidance apply to a particular deployment.

## Statute and regulator

The [Personal Data Protection Act 2010 (Act 709)](https://www.pdp.gov.my/en/akta/personal-data-protection-act-2010-reprint/) governs personal data processing in commercial transactions, subject to its scope and exceptions. The [Personal Data Protection (Amendment) Act 2024 (Act A1727)](https://www.pdp.gov.my/wp-content/uploads/2024/11/Act-A1727.pdf) amends Act 709. Its provisions commenced on different dates. The Personal Data Protection Commissioner publishes guidance and related instruments.

Section 4 defines personal data and sensitive personal data. Act A1727 adds biometric data to the latter, alongside health, political opinion, religious or similar beliefs, and the commission or alleged commission of an offence. The definition of personal data excludes information processed for a credit reporting business carried on by a credit reporting agency under the Credit Reporting Agencies Act 2010.

## Reversible pseudonyms

TAPISAN can replace detected values with tokens and keep the mapping locally. The mapping makes those tokens reversible. Treat reversible pseudonyms as personal data where individuals remain identifiable; this is a cautious interpretation of the statutory definition, not a quoted statutory rule about pseudonymisation. TAPISAN does not establish that data is anonymous or that a deployment complies with the PDPA.

## Relevant provisions

- The Security Principle in section 9 requires practical steps to protect personal data. Act A1727 extends the obligation to data processors through section 5(1a). A detector can support security but cannot guarantee that sensitive text is found.
- Section 12A addresses appointment of data protection officers by controllers and processors. The Commissioner's [DPO guidance](https://www.pdp.gov.my/ppdpv1/wp-content/uploads/2025/08/GP_DPO_ENG.pdf) and [registration page](https://daftar.pdp.gov.my/v1/dpo-register) explain the conditions for mandatory appointment. Check the applicable conditions rather than assuming every deployment must appoint one.
- Section 12B addresses breach notification. The [Commissioner's breach notification guideline](https://www.pdp.gov.my/wp-content/uploads/2025/08/GP_DBN_ENG.pdf) describes reportability, significant harm, timing and notification to affected subjects. Assess a vault or process compromise against the applicable requirements; a compromise is not automatically a notifiable breach in every case.
- Section 129 addresses transfers outside Malaysia. Act A1727 amends the destination criteria and exceptions. Sending personal data to an overseas provider may require a transfer assessment. Reversible tokenisation alone does not establish a lawful transfer basis.
- The data protection principles also address data adequacy and retention, including sections 6 and 10. A controller must decide what data to send and how long to retain it.

## Deployment considerations

Choose a policy for the actual data and keep the vault and any key under access control. The default vault is in memory; optional persistent storage introduces a separate key and database to protect. Restrict proxy access and plan for a process or vault compromise.

The statistics store records counts and metadata, not a full record of the text sent or withheld. It cannot prove that all personal data was removed. Its residual count is limited to what the detector can find. See [evaluation](EVALUATION.md) and the [threat model](THREAT-MODEL.md).

The Malaysian sensitive-attribute recognizers use literal dictionaries. They can flag a general discussion with no identified person and miss paraphrases or unfamiliar terms. They do not detect biometric templates, and the proxy does not OCR images in agent traffic. `Policy.pdpa_sensitive` controls these dictionaries; disabling them does not disable identifier detection.
