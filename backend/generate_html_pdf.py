from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

text = [
    "Basics of HTML",
    "\n",
    "1. What is HTML?",
    "HTML stands for HyperText Markup Language. It is used to create the structure of web pages.",
    "\n",
    "2. Basic Structure",
    "\n",
    "<!DOCTYPE html>\n",
    "<html>\n",
    "  <head>\n",
    "    <title>Page Title</title>\n",
    "  </head>\n",
    "  <body>\n",
    "    <!-- Content goes here -->\n",
    "  </body>\n",
    "</html>\n",
    "\n",
    "3. Common Elements",
    "\n",
    "- Headings: <h1> to <h6>\n",
    "- Paragraph: <p>\n",
    "- Links: <a href=\"\">\n",
    "- Images: <img src=\"\" alt=\"\">\n",
    "- Lists: <ul>, <ol>, <li>\n",
    "- Forms: <form>, <input>, <button>\n",
    "\n",
    "4. Attributes",
    "\n",
    "Attributes provide additional information about elements. Example: <a href=\"https://example.com\">Link</a>\n",
    "\n",
    "5. Semantic Tags (HTML5)",
    "\n",
    "<header>, <nav>, <section>, <article>, <aside>, <footer>\n",
    "\n",
    "6. Best Practices",
    "\n",
    "- Use semantic tags for better accessibility.",
    "- Keep HTML clean and well‑structured.",
    "- Validate your code using W3C validator."
]

c = canvas.Canvas("html_basics.pdf", pagesize=letter)
width, height = letter
x = 50
y = height - 50
for line in text:
    if line == "\n":
        y -= 12
    else:
        c.drawString(x, y, line)
        y -= 12
    if y < 50:
        c.showPage()
        y = height - 50
c.save()
print("PDF generated: html_basics.pdf")
