name: Auto Empires QR Gift Bot

on:
  schedule:
    - cron: '*/15 * * * *'
  workflow_dispatch:

permissions:
  contents: write

jobs:
  build-qr-gifts:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies (with HEIC support)
        run: |
          python -m pip install --upgrade pip
          pip install pillow pillow-heif qrcode cryptography requests

      - name: Generate QR Gifts & Portfolio
        env:
          DISCORD_BOT_TOKEN: ${{ secrets.DISCORD_BOT_TOKEN }}
          QR_ORDERS_CHANNEL_ID: ${{ secrets.QR_ORDERS_CHANNEL_ID }}
          GROQ_API_KEY: ${{ secrets.GROQ_API_KEY }}
          WHATSAPP_NUMBER: ${{ secrets.WHATSAPP_NUMBER }}
        run: python qr_gift.py

      - name: Clean temporary QR PNGs & Commit updates
        run: |
          rm -f QR_Front_*.png QR_Back_*.png QR_Sticker_*.png
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add index.html gifts/ processed_qr_orders.json
          if ! git diff --cached --quiet; then
            git commit -m "Update QR gifts and portfolio"
            git push
          fi
