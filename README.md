Access over Tailscale
SunShop is running and loads at http://100.69.150.61:8080 from this PC.

This PC was already on Tailscale (logged in as cnt25), and the network it's on is a large shared Cambridge one with over 100 devices. For lab members:

Install Tailscale from tailscale.com/download.
Sign in with their Cambridge account. That should put them on the same Tailscale network, but please confirm with one person first.
Open http://100.69.150.61:8080 and log in with their SunShop account.
Notes:

Use the number, not a name: .ts.net names don't work on this Tailscale network. The address won't change.
Other people on the shared network can reach the login page, but only staff can create accounts, so they can't get in.
I can't test from another device myself. Please try it on your phone with Tailscale installed and Wi-Fi turned off.
I updated serve.py to detect the Tailscale address automatically and use it in the links inside notification emails. Start the site with start_sunshop.bat as before.


## Email notifications

Until a mail account is set up, emails are only written to `logs\server.log`. To send real emails:

1. Copy `email_settings.example` to `.email` and fill in the mailbox and password (`.email` is not committed to git).
2. Test it: `.venv\Scripts\python manage.py send_test_email --purchasers`
3. Restart SunShop.

Purchasers are everyone in the **Purchaser** group with an email address. They get an email when:
- a small purchase is submitted;
- a request is approved and ready to order;
- a request of £2,000 or more is submitted (copied in on the approval email);
- someone comments.
