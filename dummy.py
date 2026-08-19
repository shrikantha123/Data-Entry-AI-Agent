def check():
    service_checks = [
            ("Gmail API", 10),
            ("Vision OCR", 20),
            ("Gemini Extraction", 30),
            ("Google Sheets", 40)
        ]

    status=[probe(name,point) for name,point in service_checks]
    return status

def probe(name,point):
    return 10*point

print(check())