# (Daily) Mail Validator
## Information
ℹ️ This script was created with use of google gemini.

We had the problem we received lots of mails from the daily jobs. Such like these:
 - WSUS Updates
 - Multiple Backup Jobs
 - Network Backup Jobs
 We got around 20+. And yes they could be filtered but I would like to know if I miss a mail, or it could not be sent. So I do have the problem I would like to get the mail because I need to know if the job did run. **But** I don't need to check mails if some parameters are correct
--> So I would like to know if the Backup did run, but I don't need to check the mail if it succeed

And if I got so many mails in our collector mailbox it's not easy to have the overview. And if the mailbox also receives additional mails it's even harder. But if you have the possibility to run a job in the morning before the start and check the last hours, it would be nice to see an overview.

This (Daily) Mail Validator let's you configure an connection to an IMAP Server to check a Folder for some mails and check for your expected mails. A configuration for an expected mail looks like that:

    - id: 'Backup Job 002'
	    description: 'Backup Job 002'
	    sender_contains: 'server1.backupsoftware@domain.public'
	    subject_contains: 'Server1: backup successful'
	    body_must_contain: 'Job 002'
	    expected_by_time: '22:00'
	    required: true  # (Dieser Eintrag ist optional, da Standard = true)

And for that you should then receive a summary Email wich indictes if its ok or not. Starting with the subjects:

**OK:** (all expected mails received, and moved)

**WARN:** (some optional mails not received)

**FAIL:** (required mails not received)

**ERROR:** (Script Error)


For multiple configurations the body would look like
![example table](helpfiles/MailValidator.png)
(or see example.html)



## Testing

🚨 PLEASE test it on your environment on a separate mailbox!!!!! 🚨
I created an additional mailbox, connected Thunderbird to both mailboxes and copied all the Mails which should be processed to this new mailbox and did run,test and optimize the script for multiple days.

### Disclaimer

The scripts provided on this page have been tested, but I do not guarantee their accuracy, completeness. Use of the scripts is at your own risk. No guarantee is given for their error-free functioning or suitability for specific applications. Liability for damages resulting from use or malfunction is excluded. As mentioned working in our environment, but tested with a testconfiguration first.

#### Known Issues

 - Currently only one config supported
 - Currently no port specification for IMAP
 - Currently no auth for smtp

## Configuration

### config.yml - first part
Here you have to specify mailbox, server, notification receiver etc.. 
Please assure:

 - Folders have to exist
 - Target Folder only tested in root and without blanks
 - The two log file are created at the scripts base dir in the folder log
 -- one is an activity log
 -- the second is the log from the last run and will be attached to the mail (if wanted)
 
IMAP Connection
 - Connection to 993, no certificate checking

### config.yml - second part
Specify your paramaters for every mail which you expect.

