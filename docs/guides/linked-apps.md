# Linked apps

Stocktake can show the cash in your accounts beside what your shares are worth.
It reads it from **Sundries**, the budget app of the same suite, so you don't type
it twice.

## Connecting it

1. **Set its address**, once for the whole install, in **Admin → Settings** or
   `config.yaml`. It is where *this server* reaches Sundries, which is not always
   the address in your browser: with both in one Compose file it is the service's
   name.

    ```yaml
    links:
      sundries: http://sundries:8000
    ```

2. **Make a key in Sundries,** read only: **Admin → This budget → Create key**.

3. **Paste it** in Stocktake, under **Admin → Linked apps**. The portfolio's owner
   does this, and everyone in the portfolio sees the balances it brings.

## What counts as cash

Savings accounts count from the start. Tick or untick any account on the same page.
Cards are what you owe, so they are left out. Sundries' amounts have no currency of
their own, and are taken to be in your portfolio's.

The dashboard adds up the ticked accounts as **Cash**, with the date of the oldest
balance in it. It is in no total, no return and no chart, where money you moved into
savings would look like a gain.

## How it stays up to date

It is fetched when you connect, every six hours after that (`links.refresh_hours`),
and when somebody presses **Fetch now**. If Sundries can't be reached you keep the last
figures, with their date, and the dashboard says so.

It only reads, and tells Sundries nothing about what you hold. Revoke the key in
Sundries at any time.

**Disconnecting** removes the key and the accounts it brought.

## The other way

Sundries can show what your portfolio is worth, and the buys coming up. Make a
read-only key here, in the menu under your name → **Settings → API keys**, and paste
it there under **Admin → Linked apps**.
